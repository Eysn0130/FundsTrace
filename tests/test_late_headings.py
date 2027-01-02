"""Headings read only where nothing else of the table names the item (F83, F93). Synthetic rows."""
import csv
import io
from decimal import Decimal

import pytest

from app import table_archive, table_import, table_structure_reading
from app.services import imports
from test_automatic_table_import import preview
from test_direction_values import reread
from test_folder_evidence import complete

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


# F93 (table-structure-reading-v15)

@pytest.mark.parametrize("old, new", [
    *(("交易日期", name) for name in ("业务日期时间", "本笔交易日期", "动账日期", "交易时点")),
    *(("发生额", name) for name in ("账面数额", "交易数额", "本次金额", "账面数额(元)"))])
def test_more_words_for_this_postings_date_and_amount_book_it_too(old, new):
    known, near = _read(HEAD), _read(_head(**{old: new}))
    assert [(str(row["trade_time"]), row["amount"], row["balance"]) for row in near["rows"]] == [
        (str(row["trade_time"]), row["amount"], row["balance"]) for row in known["rows"]]
    assert not _read(_head(**{old: new}), version=12)["rows"]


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
    assert _held(_read(head, version=12)) == ([], {"unknown_table": 41})


@pytest.mark.parametrize("name", ["DONGZHANGSJ", "TRF_TS", "RQ", "打款那天"])
def test_a_column_of_days_under_a_heading_without_a_day_word_opens_the_table(name):
    plan = _read(_head(交易日期=name))
    assert not plan["rows"] and _held(plan) == ([1], {"missing_time": 40})
    assert _held(_read(_head(交易日期=name), version=18)) == ([], {"unknown_table": 41})
    # One row without a day, and the column is no time of the postings.
    lines = _rows(_head(交易日期=name))
    lines[7][0] = "见附件"
    assert _held(_plan(lines)) == ([], {"unknown_table": 41})


def _workbook(*tables):
    from openpyxl import Workbook

    book, raw = Workbook(), io.BytesIO()
    for place, lines in enumerate(tables):
        sheet = book.active if not place else book.create_sheet(f"表{place}")
        for line in lines:
            sheet.append(line)
    book.save(raw)
    return raw.getvalue()


def _coded(head, codes):
    return [[{"借": codes[0], "贷": codes[1]}.get(cell, cell) for cell in line] for line in _rows(head)]


@pytest.mark.parametrize("beside", [
    _coded(_head(结余="余额"), "12"), _coded(_head(交易日期="款项发生时间", 结余="余额"), "12"), [["说明"], ["本表由甲方提供"]]],
    ids=["a ledger", "a ledger that waits for its time", "a note"])
@pytest.mark.parametrize("first", [True, False], ids=["first", "last"])
def test_beside_another_sheet_such_a_heading_opens_nothing(beside, first):
    # The codes of one file are read together: 3 and 4 beside 1 and 2 would leave the ledger's codes open.
    unknown = _coded(_head(交易日期="TRF_TS", 结余="余额"), "34")
    raw = _workbook(*((beside, unknown) if first else (unknown, beside)))
    now, earlier = (table_import.parse(io.BytesIO(raw), _structure_reading=version, _source_name="syn.xlsx", suffix=".xlsx",
                                       _amount_sign=True) for version in (True, 18))
    assert _booked(now) == _booked(earlier) and len(now["rows"]) == (40 if beside[0][0] == "交易日期" else 0)
    assert [document["header_rows"] for document in now["documents"]] == [document["header_rows"] for document in earlier["documents"]]
    assert now["documents"][1 if first else 0]["header_rows"] == []


def test_beside_empty_sheets_such_a_heading_is_opened():
    plan = table_import.parse(io.BytesIO(_workbook(_rows(_head(交易日期="TRF_TS")), [], [])), _structure_reading=True,
                              _source_name="syn.xlsx", suffix=".xlsx", _amount_sign=True)
    assert _held(plan) == ([1], {"missing_time": 40})


def test_in_an_archive_such_a_heading_opens_nothing():
    import csv
    import zipfile

    def text(lines):
        out = io.StringIO()
        csv.writer(out).writerows(lines)
        return out.getvalue().encode()
    # The dollars of the unknown table are a note on the archive: the ledger beside it is not taken for yuan.
    dollars = [[*line, "币种" if not place else "USD"] for place, line in enumerate(_rows(_head(交易日期="TRF_TS")))]
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as archive:
        archive.writestr("a.csv", text(_rows(HEAD)))
        archive.writestr("b.csv", text(dollars))
    now, earlier = (table_archive.parse(io.BytesIO(raw.getvalue()), table_archive.BANK_SOURCE_EVIDENCE_PROFILE,
                                        structure_reading=version, amount_sign=True) for version in (True, 18))
    assert _booked(now) == _booked(earlier)
    assert now["stats"]["reason_counts"] == earlier["stats"]["reason_counts"] and "missing_time" not in now["stats"]["reason_counts"]


@pytest.mark.parametrize("name", ["OPEN_DT", "EXPIRE_TS"])
def test_a_column_of_days_whose_heading_names_another_event_opens_nothing(name):
    assert _held(_read(_head(交易日期=name))) == ([], {"unknown_table": 41})


@pytest.mark.parametrize("head", [
    _head(交易日期="开户日期"), _head(发生额="积分"), _head(交易日期="办理日期", 发生额="钱数"),
    # Neither side's account is named: an approval list or a contract, no ledger.
    _head(发生额="钱数", 本方账号="经办编号", 对方账号="合同编号"), _head(交易日期="审批日期")])
def test_a_table_that_may_be_no_ledger_stays_unread(head):
    # Where only the money is not named (积分), the heading is known and is no waiting row (test_heading_without_money).
    assert _held(_read(head)) == ([], {"unknown_table": 40 if "积分" in head else 41})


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
    earlier, now = _read(head, lambda i: (beside,), version=12), _read(head, lambda i: (beside,))
    assert len(earlier["rows"]) == 40 and _booked(now) == _booked(earlier) and now["mapping"] == {**earlier["mapping"], "balance": "结余"}  # 结余 is read since v25.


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
    # 办理结果 names no money: the heading is known then and is no waiting row (test_heading_without_money).
    assert _held(_plan(lines)) == ([], {"unknown_table": 20 if money == "办理结果" else 21})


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
    now, earlier = read(True), read(12)
    assert [document["header_row"] for document in now["documents"]] == [1, 1]
    assert (now["mode"], now["mapping"], now["columns"]) == (earlier["mode"], earlier["mapping"], earlier["columns"])
    assert _booked(now) == _booked(earlier) and len(now["rows"]) == 12


@pytest.mark.parametrize("above", [["", "", "", "对方信息"], ["交易信息", "", "", "对方信息", "", "交易信息"]])
def test_an_upper_level_that_says_whose_the_columns_are_opens_nothing(above):
    lines = _rows(_head(交易日期="办理日期"))
    assert _plan(lines)["documents"][0]["header_rows"] == [1]
    assert _plan([["某行交易明细", *[""] * 9], *lines])["documents"][0]["header_rows"] == [2]
    assert _plan([above, *lines])["documents"][0]["header_rows"] == []


def test_a_second_table_with_its_columns_in_another_order_opens_nothing():
    lines = _rows(_head(交易日期="办理日期"))
    money, balance = HEAD.index("发生额"), HEAD.index("结余")
    turned = [list(line) for line in lines]
    for line in turned:
        line[money], line[balance] = line[balance], line[money]
    assert _plan([*lines, *lines])["documents"][0]["header_rows"]
    assert _plan([*lines, *turned])["documents"][0]["header_rows"] == []


OWN, OTHER = "110000000000001", "6228000000000099"
FULL = ["核算账号", "产品号", "姓名", "交易时间", "顺序号", "进出标志", "交易金额", "交易后余额", "对方账号", "对方户名", "摘要",
        "传票号", "日志号", "交易行号", "交易行名", "交易渠道", "查询编号"]
SIGNED = ["核算账号", "产品号", "交易日期", "传票号", "日志号", "交易金额", "交易后余额", "摘要", "交易渠道", "交易对手账号"]


def _four(head, product="0101", rows=((500, 1500), (-200, 900), (-100, 800), (-50, 750))):
    """Four postings; without 进出标志 the sign says the way. The second one's balance does not follow the first's."""
    said = "进出标志" in head
    return [head, *([{
        "核算账号": OWN, "产品号": product(i) if callable(product) else product, "姓名": "合成甲", "交易时间": f"2026-03-0{i} 10:00:00",
        "交易日期": f"2026-03-0{i}", "顺序号": str(i), "进出标志": "进" if amount > 0 else "出",
        "交易金额": f"{abs(amount) if said else amount}.00", "交易后余额": f"{balance}.00", "对方账号": OTHER, "交易对手账号": OTHER,
        "对方户名": "合成乙", "摘要": "货款", "传票号": f"C{i}", "日志号": f"L{i}", "交易行号": "0001", "交易行名": "合成行",
        "交易渠道": "柜面", "查询编号": "Q1"}[name] for name in head] for i, (amount, balance) in enumerate(rows, 1))]


def _ways(plan):
    return [(row["amount"], row["payer_account"], row["payee_account"]) for row in plan["rows"]]


BOOKED = [(500, OTHER, OWN), (200, OWN, OTHER), (100, OWN, OTHER), (50, OWN, OTHER)]


@pytest.mark.parametrize("head", [FULL, SIGNED, [name for name in SIGNED if name != "产品号"]], ids=["flag", "signed", "alone"])
def test_the_booking_account_names_the_own_side_with_a_product_number_beside_it(head):
    plan = _plan(_four(head))
    assert plan["mapping"]["self_account"] == "核算账号" and _ways(plan) == BOOKED
    # The product number is never taken for it, however much it looks like an account.
    assert _ways(_plan(_four(head, product="990000000000009"))) == BOOKED
    if "产品号" in head:
        assert _plan(_four(head), version=13)["rows"] == []


def test_a_product_number_is_the_own_account_only_where_nothing_else_can_be():
    head = SIGNED[1:]
    plan = _plan(_four(head, product=OWN))
    assert plan["mapping"]["self_account"] == "产品号" and _ways(plan) == BOOKED
    for product in ("0101", "202603011000", OTHER, "SYN-A", lambda i: "" if i == 3 else OWN, lambda i: f"11000000000000{i}",
                    lambda i: f"11000000000000{max(i, 2)}"):
        refused = _plan(_four(head, product=product))
        assert "self_account" not in refused["mapping"] and not refused["rows"], product
    assert not _plan(_four(head, product=OWN, rows=((500, 1500),)))["rows"]
    for beside in ("账号", "查询卡号", "关联账户", "卡折号", "账户标识", "存折号", "借记卡", "户口号码", "一本通号码", "介质号", "产品名称"):
        lines = [[*line, beside if i == 0 else ""] for i, line in enumerate(_four(head, product=OWN))]
        assert _plan(lines)["mapping"].get("self_account") != "产品号", beside


STATED = "6222020200011112222"


@pytest.mark.parametrize("above", [[f"账号：{STATED}"], ["账号", STATED], [f"卡号：{STATED}", "户名：合成甲"]])
def test_an_account_the_table_states_outside_its_columns_stays_the_own_one(above):
    lines = _four(SIGNED[1:], product=OWN)
    plan = _plan([[*above, *[""] * (len(lines[0]) - len(above))], *lines])
    assert {row["self_account"] or row["self_card"] for row in plan["rows"]} == {STATED} and len(plan["rows"]) == 4
    # Stated again further down, for another part of the sheet: 产品号 is still no account.
    assert "产品号" not in _plan([*lines, [f"账号：{STATED}", *[""] * (len(lines[0]) - 1)], *lines])["mapping"].values()


@pytest.mark.parametrize("above", ["账户：12345678", "账户号码：12345678", "账户：622202****2222", "客户账户：12345678",
                                   "活期存折：12345678", "Account: 12345678", "本方：6222****2222",
                                   "合成甲(12345678)交易明细", "账户 1234", "12345678",
                                   "账户：201203011234", "账户：20120301", "账户：6222020200011112222.0", "账户：12345678.00"])
def test_a_short_or_masked_account_stated_above_keeps_the_product_number_out(above):
    lines = _four(SIGNED[1:], product=OWN)
    line = [above, *[""] * (len(lines[0]) - 1)]
    plan, before = _plan([line, *lines]), _plan([line, *lines], version=13)
    assert "产品号" not in plan["mapping"].values() and _ways(plan) == _ways(before)
    for around in ([*lines, line, *lines], [*lines, line]):
        assert "产品号" not in _plan(around)["mapping"].values()


def test_a_product_number_goes_on_under_the_heading_printed_again():
    lines = _four(SIGNED[1:], product=OWN)
    assert _ways(_plan([*lines, *lines, *lines])) == BOOKED * 3
    note = ["打印时间：2026-03-09 10:11:12", *[""] * (len(lines[0]) - 1)]
    assert _ways(_plan([note, *lines])) == BOOKED
    flagged = [[*line, "记账标志" if i == 0 else "1"] for i, line in enumerate(lines)]
    assert _ways(_plan(flagged)) == BOOKED
    for value in (lambda i: STATED, lambda i: "" if i == 2 else STATED, lambda i: "6222 0202 0001 1112 222", lambda i: "622202****2222"):
        numbered = [[*line, "储蓄号" if i == 0 else value(i)] for i, line in enumerate(lines)]
        assert not _plan(numbered)["rows"]


def test_a_sheet_or_a_file_named_after_the_account_names_the_own_side():
    import openpyxl

    for sheet, file in ((STATED, "syn.xlsx"), ("Sheet1", f"{STATED}.xlsx")):
        book, data = openpyxl.Workbook(), io.BytesIO()
        book.active.title = sheet
        for line in _four(SIGNED[1:], product=OWN):
            book.active.append(line)
        book.save(data)
        data.seek(0)
        plan = table_import.parse(data, suffix=".xlsx", _source_name=file, _structure_reading=True, _amount_sign=True)
        assert {row["self_account"] for row in plan["rows"]} == {STATED} and len(plan["rows"]) == 4, (sheet, file)


# Balances named by their own heading (table-structure-reading-v16)
@pytest.mark.parametrize("name", ["本次余额", "结存余额", "本次余额(元)"])
def test_a_heading_that_names_the_balance_is_read_without_a_question(name):
    known, plain = _read(_head(结余="余额")), _read(_head(结余=name))
    assert [row["balance"] for row in plain["rows"]] == [row["balance"] for row in known["rows"]]
    assert all(row["balance"] is not None for row in plain["rows"])


def test_the_balance_now_and_a_serial_number_that_may_count_rows_are_left_to_a_question():
    for name in ("当前余额", "当前账面余额"):
        previous = _read(_head(结余=name), version=24)
        assert len(previous["rows"]) == 40 and all(row["balance"] is None for row in previous["rows"])
    # The newer template rule recognizes a changing 当前余额. Every step of
    # the synthetic ledger is determined independently by the written side.
    amounts = _read(_head(结余="当前余额"))["rows"]
    assert len(amounts) == 40
    balance = Decimal("100000.00")
    for i, row in enumerate(amounts):
        step = Decimal(100 + i * 7)
        balance += step if i % 3 == 0 else -step
        assert Decimal(row["balance"]) == balance
    untouched = _read(_head(结余="当前账面余额"))["rows"]
    assert len(untouched) == 40 and all(row["balance"] is None for row in untouched)
    for name in ("流水序号", "交易流水序号", "业务流水", "系统流水", "核心流水", "业务流水号"):
        assert not any(row["trade_no"] for row in _read(_head(name, 凭证号="柜员"), lambda i: (f"8{i * 37:06d}",))["rows"])


def test_an_earlier_reading_still_reads_its_own_stamps():
    rows = "\n".join(["交易时间,本方账号,借贷标志,交易金额,对方账号", *(
        f"2020-01-{n + 1:02d}-03.04.05.123456,SYN-A,贷,{n + 1}.00,SYN-B{n}" for n in range(12))]).encode()
    for version in (15, True):
        plan = table_import.parse(io.BytesIO(rows), suffix=".csv", _structure_reading=version, _amount_sign=True)
        assert len(plan["rows"]) == 12, version


@pytest.mark.parametrize("name,number", [
    ("流水序号", lambda n: str(n + 1)), ("业务流水", lambda n: str(n + 1)), ("业务流水", lambda n: str(100001 + n)),
    ("业务流水", lambda n: str(20260405000001 + n))])
@pytest.mark.parametrize("headers", [1, 2])
def test_two_exports_that_number_their_own_rows_count_their_common_postings_once(client, make_case, name, number, headers):
    from test_automatic_table_import import preview
    from test_folder_evidence import complete
    case = make_case()
    for part, places in enumerate((range(0, 12), range(5, 20))):
        rows = [f"2026-01-{place + 1:02d} 10:0{place % 6}:00,SYN-A,合成甲,贷,{place * 7 + 100}.00,SYN-B{place},合成乙{place},{number(n)}"
                for n, place in enumerate(places)]
        content = "\n".join([f"交易时间,本方账号,本方户名,借贷标志,交易金额,对方账号,对方户名,{name}"] * headers + rows).encode()
        complete(client, case, preview(client, case, content, f"synthetic-{part}.csv"), ready=True)
    found = client.get(f"/api/v1/cases/{case}/flows").json()
    assert len(found["items"]) == 20


def test_it_does_not_compete_with_a_registered_heading_nor_with_its_own_kind():
    known = _read(_head(结余="余额"))
    beside = _read(_head("结存余额", 结余="余额"), lambda i: ("9.00",))
    assert [row["balance"] for row in beside["rows"]] == [row["balance"] for row in known["rows"]]
    # Two of them, and nothing says which: neither is taken.
    twins = _read(_head("结存余额", 结余="本次余额"), lambda i: ("9.00",))
    assert len(twins["rows"]) == len(known["rows"]) and not any(row["balance"] for row in twins["rows"])


# table-structure-reading-v22

def _chosen(name):
    text = io.StringIO()
    csv.writer(text).writerows(_rows(_head(发生额=name)))
    parsed = imports._parse(io.BytesIO(text.getvalue().encode()), suffix=".csv", table_profile=imports.TABLE_PROFILE,
                            model_columns={("table.csv", 1): {"amount": (7, table_import.ADMITTED_COLUMN)}})
    return parsed[0].attrs["table_plan"]["rows"]


@pytest.mark.parametrize("name, factor", [
    ("款项多少(元)", 1), ("款项多少（元）", 1), ("款项多少[人民币元]", 1), ("款项多少(单位：元)", 1), ("款项多少(千元)", 1000),
    ("款项多少(万元)", 10000), ("款项多少(角)", "0.1"), ("款项多少(分)", "0.01")])
def test_an_unknown_amount_heading_that_writes_its_unit_waits_and_is_then_read_in_that_unit(name, factor):
    plan = _read(_head(发生额=name))
    assert not plan["rows"] and _held(plan) == ([1], {"missing_amount": 40})
    # The headings it does know are read, as beside an unknown one without a unit.
    fields = {entry["field"] for entry in plan["mapping_evidence"]}
    assert fields == {entry["field"] for entry in _read(_head(发生额="款项多少"))["mapping_evidence"]} >= {
        "direction", "summary", "self_account"}
    assert [row["amount"] for row in _chosen(name)] == [Decimal(100 + i * 7) * Decimal(factor) for i in range(40)]
    # What was read before is replayed as it was.
    assert _held(_read(_head(发生额=name), version=21)) == ([], {"unknown_table": 41})


@pytest.mark.parametrize("name", [
    "款项多少(元]", "款项多少(-元)", "款项多少(万元", "款项多少(美元)", "款项多少(百万元)", "款项多少(件)", "甲乙(元)", "授信金额(元)",
    "交易笔数(元)"])
def test_a_unit_that_is_malformed_or_unknown_or_beside_another_item_opens_nothing(name):
    plan = _read(_head(发生额=name))
    assert not plan["rows"] and _held(plan) == _held(_read(_head(发生额=name), version=21))


def test_a_unit_beside_a_heading_for_the_day_opens_nothing():
    assert _held(_read(_head(交易日期="办理日期(元)"))) == ([], {"unknown_table": 41})


def test_the_user_names_the_amount_written_in_ten_thousands_and_it_is_booked_in_yuan(client, make_case):
    text = io.StringIO()
    csv.writer(text).writerows(_rows(_head("凭证号1", 发生额="款项多少(万元)"), lambda i: ("9",))[:4])
    case = make_case()
    view = preview(client, case, text.getvalue().encode())
    # Nothing is counted before the column is named, and the known columns are recognized.
    assert view["stats"]["accepted"] == 0 and view["stats"]["reason_counts"] == {"missing_amount": 3}
    assert "amount" not in view["mapping"] and {"trade_time", "direction", "self_account", "summary"} <= set(view["mapping"])
    ready = reread(client, case, view, {**view["mapping"], "amount": "款项多少(万元)"}).raise_for_status().json()
    assert complete(client, case, ready, ready=True)["result"]["ok"] == 3
    rows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").raise_for_status().json()["items"]
    assert sorted((row["amount"], row["currency"]) for row in rows) == [
        ("1000000.00", "CNY"), ("1070000.00", "CNY"), ("1140000.00", "CNY")]


@pytest.mark.parametrize("name", [
    "美元款项(万元)", "款项(港币)多少(元)", "款项$多少(元)", "日元款项(分)", "万元款项多少(元)", "款项多少(万元)(元)", "款项多少(元)(万元)",
    "款项多少/万元(元)", "款项万元(元)", "款项多少(元/万元)",
    "款项(万元)(本币)", "款项(万元)(¥)", "万元款项(本币)", "款项(分)(人民币)", "仟元款项(元)", "款项(万)合计(元)", "款项(千)合计(万元)",
    "款项(单位元)(万元)", "款项(CNY元)(万元)", "款项yuan(万元)", "款项(单位分)(元)", "款项(w)(元)", "款项(thousandyuan)(元)"])
def test_a_heading_that_also_says_another_currency_or_unit_is_never_read_in_yuan(name):
    plan = _read(_head(发生额=name))
    assert not plan["rows"] and _held(plan) == _held(_read(_head(发生额=name), version=21))
    # Another column of the table may open it: also then the column is named in vain.
    with table_structure_reading.reading(True):
        assert table_import._chosen_money(name, imports.TABLE_PROFILE)[1]["factor"] is None


@pytest.mark.parametrize("name", [
    "折人民币款项(元)", "人民币款项(元)", "款项(人民币)(元)", "款项(元)(人民币)", "款项(元)(元)", "人民币(元)", "款项(元)(本币)", "款项(¥)",
    "款项(Amount)(元)", "账面数额/Amount(元)", "款项部分(元)", "费用拆分(元)", "款项(ATM)(元)", "款项(单位元)(元)"])
def test_yuan_said_twice_or_a_word_that_is_no_unit_keeps_the_unit(name):
    with table_structure_reading.reading(True):
        assert table_import._chosen_money(name, imports.TABLE_PROFILE)[1]["factor"] == 1


def test_beside_another_sheet_a_sum_that_writes_its_unit_opens_nothing():
    # The dollars of the unknown table are a note on the file: the ledger beside it is not taken for yuan.
    dollars = _rows(_head("币种", 发生额="款项多少(元)"), lambda i: ("USD",))
    plans = [table_import.parse(io.BytesIO(_workbook(_rows(HEAD), dollars)), _structure_reading=version, _source_name="syn.xlsx",
                                suffix=".xlsx", _amount_sign=True) for version in (21, True)]
    assert _booked(plans[0]) == _booked(plans[1]) and len(plans[1]["rows"]) == 40
    assert plans[1]["stats"]["reason_counts"] == plans[0]["stats"]["reason_counts"]
