"""Money in and money out in two columns: both are read, or the rows wait; none is lost as a zero. Synthetic only."""
import io
from collections import Counter
from decimal import Decimal

import pytest

from app import table_import
from test_automatic_table_import import preview

INS = ("存入金额", "收入金额", "转入金额", "贷方金额", "贷方发生额", "收入", "存入", "进账金额", "汇入金额", "收款金额", "存款金额", "入账金额",
       "存入数", "转入发生额", "贷方数")
OUTS = ("转出金额", "支出金额", "支取金额", "出账金额", "支出", "取出金额", "借方金额", "借方发生额", "汇出金额", "付款金额", "取款金额",
        "支取数", "转出发生额", "借方数")
MOVES = (("100.00", None), (None, "40.00"), ("25.00", None), (None, "5.00"))


def table(first, second, moves=MOVES, *, empty="0.00", extra="", cells=()):
    """A small ledger; `cells` are the extra column's values."""
    balance, lines = 1000, [f"账号,交易日期,{first},{second},账户余额,对方账号,对方名称" + (f",{extra}" if extra else "")]
    for n, (one, two) in enumerate(moves):
        balance += (Decimal(one or 0) - Decimal(two or 0)) if first in INS else (Decimal(two or 0) - Decimal(one or 0))
        lines.append(f"6200990000000000001,2024-03-0{n + 1},{one or empty},{two or empty},{balance:.2f},600099000000000001{n},虚构{n}"
                     + (f",{cells[n]}" if extra else ""))
    return ("\n".join(lines) + "\n").encode()


def read(raw):
    return table_import.parse(io.BytesIO(raw), suffix=".csv", _structure_reading=True, _source_name="sides.csv")


def settled(raw):
    """(accepted, in, out, unresolved) of a parse, or None where no table is read at all."""
    try:
        stats = read(raw)["stats"]
    except table_import.TableImportError:
        return None
    totals = (stats.get("currency_direction_totals") or {}).get("CNY", {})
    return stats["accepted"], totals.get("in", "0.00"), totals.get("out", "0.00"), stats["unresolved"]


@pytest.mark.parametrize("empty", ("0.00", "", "-"))
@pytest.mark.parametrize("money_in", INS)
def test_both_sides_are_read_or_the_other_side_waits(money_in, empty):
    for money_out in OUTS:
        turned = [(two, one) for one, two in MOVES]
        for raw in (table(money_in, money_out, empty=empty), table(money_out, money_in, turned, empty=empty)):
            found = settled(raw)
            if money_in != "入账金额" or found and found[0] == 4:
                assert found == (4, "125.00", "45.00", 0), (money_in, money_out, found)
            else:
                # 入账金额 may be the posted amount of either side: what only it states waits, and is never a zero.
                assert found is None or found[0] + found[3] >= 4 and found[3] >= 2, (money_in, money_out, found)


@pytest.mark.parametrize("unread", ("划拨数额", "MOV_IN", "某项金额", "进项"))
def test_a_zero_beside_money_in_a_column_nobody_reads_waits(unread):
    raw = table("转出金额", unread, [(two, one) for one, two in MOVES])
    result = read(raw)
    assert result["stats"]["unresolved"] == 2 and result["stats"]["reason_counts"] == {"transaction_valid": 2, "missing_amount": 2}


@pytest.mark.parametrize("extra, cells", [
    ("手续费", ("2.00",) * 5), ("冻结金额", ("300.00",) * 5), ("可用余额", ("900.00",) * 5), ("汇率", ("7.1000",) * 5),
    ("柜员", ("0012",) * 5), ("经度", ("116.3912",) * 5), ("摘要", ("利息",) * 5)])
def test_a_column_that_names_another_item_neither_holds_a_zero_nor_becomes_the_other_side(extra, cells):
    raw = table("转出金额", "存入金额", [*((two, one) for one, two in MOVES), (None, None)], extra=extra, cells=cells)
    result = read(raw)
    assert result["stats"]["reason_counts"] == {"transaction_valid": 4, "zero_amount": 1}
    assert result["stats"]["currency_direction_totals"]["CNY"] == {"in": "125.00", "out": "45.00"}


@pytest.mark.parametrize("extra", ("手续费", "冻结金额", "可用余额", "原币金额", "外币金额"))
def test_one_side_alone_never_takes_a_neighbour_for_the_other_side(extra):
    raw = table("转出金额", extra, [("40.00", "2.00"), ("5.00", "1.00")])
    stats = read(raw)["stats"]
    assert stats["currency_direction_totals"]["CNY"]["in"] == "0.00"


@pytest.mark.parametrize("second", ("转入金额", "收入金额"))
def test_two_columns_of_one_side_choose_none_for_the_pair(second):
    raw = table("存入金额", "转出金额", extra=second, cells=("100.00", "0.00", "25.00", "0.00"))
    found = settled(raw)
    assert found is None or found[1] in ("0.00", "125.00") and (found[1] == "125.00" or found[3] == 2)


def test_a_reversal_in_red_stays_on_its_own_side():
    raw = table("存入金额", "转出金额", [("100.00", None), (None, "40.00"), (None, "-40.00")])
    # The balance of the third row, which goes up again, is no proof of a reversal nobody wrote: the row waits.
    assert settled(raw) == (2, "100.00", "40.00", 1) and read(raw)["stats"]["reason_counts"] == {"transaction_valid": 2, "negative_amount": 1}


def test_the_whole_import_does_not_go_on_alone_while_money_waits(client, make_case):
    view = preview(client, make_case("one side"), table("转出金额", "某项金额", [(two, one) for one, two in MOVES]))
    assert view["automatic"] is False and view["table_summary"]["reason_counts"]["missing_amount"] == 2
    view = preview(client, make_case("both sides"), table("存入金额", "转出金额"))
    assert view["table_summary"]["currency_direction_totals"] == {"CNY": {"in": "125.00", "out": "45.00"}}


def test_a_scale_in_the_heading_of_a_crossed_side_is_kept():
    raw = table("转入金额(万元)", "取出金额(万元)", [("1.00", None), (None, "0.50")])
    totals = read(raw)["stats"]["currency_direction_totals"]["CNY"]
    assert totals == {"in": "10000.00", "out": "5000.00"}


@pytest.mark.parametrize("zero", ("0", "0.00", ""))
@pytest.mark.parametrize("first, second", [("100", "1250"), ("100.00", "1250.00"), ("0.01万", "0.125万"), ("100元", "¥1250"), ("+100", "1250.00CR"),
                                           ("人民币100.00", "1,250.00"), ("1,00.00", "约100.00"), ("1234567890", "100.00(USD)")])
def test_a_zero_is_passed_over_only_beside_columns_proved_to_hold_no_payment(zero, first, second):
    held = ("甲栏", "Inflow", "PAID", "手续费收入", "税费返还", "发票收入", "存入本金", "可用转入", "贷方流水", "工资收入", "利息收入", "进项", "凭证金额",
            "应收", "合计", "对手金额", "设备款", "消费", "缴费", "Amount Paid", "柜员收款金额", "网点存入金额", "对应付款金额", "基本金额", "保证金存入", "退税金额",
            "收入合计", "Total Credit")
    other = ("交易流水", "交易笔数", "柜员代码", "凭证类型", "现金标志", "日志号", "传票号", "交易柜员号", "查询账号", "网点代码", "手续费", "手续费(元)",
             "工本费", "可用余额", "冻结金额", "起息日", "TXN_ID", "tellerNo", "备注", "对手银行行名", "登录地点信息", "账面结存", "上笔结存", "账户现额")
    for unread in held + other:
        raw = (f"账号,交易日期,支出金额,{unread},对方账号\n6200990000000000001,2024-03-01,{zero},\"{first}\",6000990000000000011\n"
               "6200990000000000001,2024-03-02,40.00,,6000990000000000012\n"
               f"6200990000000000001,2024-03-03,{zero},\"{second}\",6000990000000000013\n").encode()
        reasons = read(raw)["stats"]["reason_counts"]
        passed = "zero_amount" if zero else "missing_amount"
        # A code has no cents, no unit of money and no sign of currency.
        codes = ("交易流水", "柜员代码", "凭证类型", "现金标志", "日志号", "传票号", "交易柜员号", "查询账号", "网点代码", "TXN_ID", "tellerNo")
        sums = sum(cell not in ("100", "1250", "+100", "1234567890", "0.125万") for cell in (first, second)) if unread in codes else 0
        expected = Counter({"transaction_valid": 1}) + Counter({"missing_amount" if unread in held else passed: 2 - sums}) + Counter(
            {"missing_amount": sums})
        assert reasons == dict(expected), (unread, reasons)


def test_a_code_beside_a_zero_is_no_sum_only_where_its_heading_says_so():
    for heading, reasons in (("产品代码", {"transaction_valid": 1, "zero_amount": 2}), ("某栏", {"transaction_valid": 1, "missing_amount": 2})):
        raw = (f"账号,交易日期,支出金额,{heading},对方账号\n6200990000000000001,2024-03-01,0.00,0012,6000990000000000011\n"
               "6200990000000000001,2024-03-02,40.00,0012,6000990000000000012\n6200990000000000001,2024-03-03,0.00,1234567890123456,6000990000000000013\n").encode()
        assert read(raw)["stats"]["reason_counts"] == reasons, heading


@pytest.mark.parametrize("first, second", [("甲栏", "乙栏"), ("Outflow", "Inflow"), ("某项金额", "他项金额")])
def test_naming_one_of_two_unread_sums_leaves_the_rows_of_the_other_waiting(client, make_case, first, second):
    rows = [("贷", "100.00", "0.00"), ("借", "0.00", "40.00"), ("贷", "25.00", "0.00"), ("借", "0.00", "5.00")]
    raw = (f"账号,交易日期,借贷标志,{first},{second},对方账号\n" + "".join(
        f"6200990000000000001,2024-03-0{n},{flag},{one},{two},600099000000000001{n}\n" for n, (flag, one, two) in enumerate(rows, 1))).encode()
    case = make_case()
    view = preview(client, case, raw)
    assert view["table_summary"]["reason_counts"] == {"missing_amount": 4}
    again = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview",
                        json={"mode": view["mode"], "mapping": {**view["mapping"], "amount": first}})
    assert again.status_code == 200, again.text
    assert again.json()["table_summary"]["reason_counts"] == {"transaction_valid": 2, "missing_amount": 2}


@pytest.mark.parametrize("version", [23, 24, 25, 26, 27, True])
def test_each_recorded_reader_replays_the_actual_deposit_column(version):
    plan = table_import.parse(io.BytesIO(table("存入金额", "转出金额")), suffix=".csv",
                              _structure_reading=version, _source_name="sides.csv", _amount_sign=True)
    accepted = [r["source_row"] for r in plan["records"] if r["disposition"] == "accepted"]
    assert accepted == ([3, 5] if version == 23 else [2, 3, 4, 5])
    assert sorted(Decimal(row["amount"]) for row in plan["rows"]) == (
        [Decimal("5"), Decimal("40")] if version == 23 else [Decimal(x) for x in ("5", "25", "40", "100")])


def _formerly(monkeypatch, client, case, raw):
    """The original imported as the program before `table-structure-reading-v24` read it."""
    from app import table_structure_reading
    from app.services import imports, upgrade_reread
    from test_ordinary_role_headers import _commit

    with monkeypatch.context() as old:
        # Recreate the former reader, not just the old pair check. V25 can
        # also recognize both columns through the unseen-heading vocabulary.
        parse = table_import.parse

        def at_23(*args, **kwargs):
            if kwargs.get("_structure_reading") is True:
                kwargs["_structure_reading"] = 23
            return parse(*args, **kwargs)

        old.setattr(table_import, "parse", at_23)
        old.setattr(table_structure_reading, "POLICY", "table-structure-reading-v23")
        old.setattr(upgrade_reread, "REREAD_GENERATION", 81)
        old.setattr(imports, "_READING_GATES", {**imports._READING_GATES, "table_structure": (23, table_structure_reading.REPREVIEW)})
        view = preview(client, case, raw)
        old_job = _commit(client, case, view)
        assert old_job["stage"] == "done"
        assert old_job["result"]["readings"]["table_structure"] == "table-structure-reading-v23"
    return view


def _money(database, case):
    return sorted((str(row["amount"]), row["payer_account"], row["payee_account"], row["id"]) for row in database.q_raw(
        "select id,amount,payer_account,payee_account from flows where case_id=?", [int(case)]))


@pytest.mark.parametrize("first, second", [("存入金额", "转出金额"), ("转出金额", "存入金额")])
def test_an_original_read_on_one_side_gains_the_other_by_itself_and_can_be_returned(client, database, make_case, monkeypatch, first, second):
    from app.services import upgrade_reread
    from test_ordinary_role_headers import cold_reopen, status

    case, raw = make_case("one side read"), table(first, second, MOVES if first == "存入金额" else [(two, one) for one, two in MOVES])
    view = _formerly(monkeypatch, client, case, raw)
    assert len({"income_amt", "expense_amt"} & set(view["mapping"])) == 1
    before = _money(database, case)
    assert len(before) == 2
    cold_reopen(database)
    upgrade_reread.run_pending()
    now = status(client, case)
    assert (now["state"], now["needs_review"]) == ("current", [])
    [entry] = now["summary"]["by_currency"]
    assert (entry["added"], entry["removed"], entry["changed"]) == (2, 0, 0)
    after = _money(database, case)
    assert {row[:3] for row in before} < {row[:3] for row in after} and sorted(row[0] for row in after) == ["100.00", "25.00", "40.00", "5.00"]
    reverted = client.post(f"/api/v1/cases/{case}/reread/revert", json={"expected_revision": now["revert_revision"]})
    assert reverted.status_code == 200, reverted.text
    assert [row[:3] for row in _money(database, case)] == [row[:3] for row in before]


@pytest.mark.parametrize("other", ["unread", "changed"])
def test_an_original_that_lacks_a_side_and_gains_it_not_by_itself_says_so(client, database, make_case, monkeypatch, other):
    """The other side stands under a heading nobody knows, or a counted row would change: the case names the lacking side."""
    from app.services import upgrade_reread
    from test_ordinary_role_headers import cold_reopen, status

    case = make_case("one side read")
    raw = (table("转出金额", "某项金额", [(two, one) for one, two in MOVES]) if other == "unread" else table("存入金额", "转出金额"))
    view = _formerly(monkeypatch, client, case, raw)
    if other == "changed":
        monkeypatch.setattr(upgrade_reread, "_keeps_every_row", lambda *_: False)
    before = _money(database, case)
    cold_reopen(database)
    upgrade_reread.run_pending()
    [held] = status(client, case)["needs_review"]
    assert (held["source_id"], held["reason"]) == (view["import_id"], "reread_zero_rows_wait" if other == "unread" else "reread_one_side_missing")
    assert _money(database, case) == before


@pytest.mark.parametrize("newest_first", [False, True])
@pytest.mark.parametrize("heading", ["手续费", "税额", "累计金额"])
def test_a_zero_row_whose_balance_moves_by_a_figure_beside_it_waits(client, make_case, heading, newest_first):
    """5.00 and 3.50 left the account; the third zero row writes a fee, and its balance stands still."""
    balance, rows = 1000, []
    for n, (amount, beside, left) in enumerate([(100, "0.00", 100), (0, "5.00", 5), (40, "0.00", 40), (0, "7.00", 0), (0, "3.50", Decimal("3.50")), (60, "2.00", 60)], 1):
        balance -= left
        rows.append(f"6200990000000000001,2024-03-{n:02d} 10:00:00,{amount}.00,借,{beside},{balance:.2f},600099000000000001{n}")
    raw = (f"账号,交易时间,交易金额,借贷标志,{heading},账户余额,对方账号\n" + "\n".join(rows[::-1] if newest_first else rows) + "\n").encode()
    view = preview(client, make_case(), raw)
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 3, "missing_amount": 2, "zero_amount": 1}


@pytest.mark.parametrize("cell", ["₩40", "₹ 40", "支出40元", "40元0角", "金额100", "付款 12", "四十块", "40 USD"])
def test_a_figure_beside_a_sign_or_word_of_money_holds_a_zero_row(cell):
    raw = f"账号,交易日期,收入金额,某栏,对方账号\n6200990000000000001,2024-03-01,0.00,{cell},6000990000000000011\n6200990000000000001,2024-03-02,40.00,,6000990000000000012\n"
    assert read(raw.encode())["stats"]["reason_counts"] == {"transaction_valid": 1, "missing_amount": 1}


@pytest.mark.parametrize("heading, held", [("用款额度", 1), ("增加额度", 1), ("减少额度", 1), ("现额", 1), ("额度", 1), ("数量", 1),
                                           ("授信额度", 0), ("可用额度", 0), ("单笔限额", 0), ("冻结金额", 0)])
def test_only_a_heading_that_proves_a_limit_lets_a_zero_row_pass(heading, held):
    raw = f"账号,交易日期,收入金额,{heading},对方账号\n6200990000000000001,2024-03-01,0.00,100.00,6000990000000000011\n6200990000000000001,2024-03-02,40.00,,6000990000000000012\n"
    assert read(raw.encode())["stats"]["reason_counts"].get("missing_amount", 0) == held


def charged(rows, heads="手续费,税额"):
    """What becomes of rows (account, day, amount, charges, balance)."""
    raw = f"账号,交易时间,交易金额,借贷标志,{heads},账户余额,对方账号\n" + "".join(
        f"620099000000000000{own},2024-03-{day:02d} 10:00:00,{amount},借,{charges},{left},6000990000000000011\n" for own, day, amount, charges, left in rows)
    return read(raw.encode())["stats"]["reason_counts"]


@pytest.mark.parametrize("tax, left", [("0.12", "897.88"), ("2.00", "896.00"), ("-0.50", "898.50")])
@pytest.mark.parametrize("newest_first", [False, True])
def test_two_charges_that_together_moved_the_balance_hold_the_zero_row(newest_first, tax, left):
    rows = [(1, 1, "100.00", "0.00,0.00", "900.00"), (1, 2, "0.00", f"2.00,{tax}", left), (1, 3, "0.00", "7.00,1.00", left)]
    assert charged(rows[::-1] if newest_first else rows) == {"transaction_valid": 1, "missing_amount": 1, "zero_amount": 1}


def test_a_blank_balance_of_one_account_hides_no_fee_of_another():
    rows = [(1, 1, "100.00", "0.00,0.00", "900.00"), (2, 1, "5.00", "0.00,0.00", ""), (1, 2, "0.00", "2.00,0.00", "898.00")]
    assert charged(rows)["missing_amount"] == 1


@pytest.mark.parametrize("newest_first", [False, True])
def test_a_waived_fee_before_a_payment_of_the_same_sum_holds_nothing(newest_first):
    rows = [(1, 1, "100.00", "0.00,0.00", "900.00"), (1, 2, "0.00", "2.00,0.00", "900.00"), (1, 3, "2.00", "0.00,0.00", "898.00")]
    assert charged(rows[::-1] if newest_first else rows) == {"transaction_valid": 2, "zero_amount": 1}


@pytest.mark.parametrize("heading, held", [("转账手续费", False), ("取现手续费", False), ("汇划费", False), ("交易限额", False), ("Refund fee", True), ("退手续费", True), ("赎回份额", True)])
def test_a_charge_for_a_transfer_is_a_charge(heading, held):
    rows = [(1, 1, "100.00", "0.00", "900.00"), (1, 2, "0.00", "7.00", "900.00")]
    assert charged(rows, heading).get("missing_amount", 0) == held


@pytest.mark.parametrize("heads, cells", [("手续费", ["5.00", "0.00"]), ("某栏", ["0012", "0012"])])
def test_a_zero_row_that_now_waits_is_no_missing_side(client, database, make_case, monkeypatch, heads, cells):
    from app.services import upgrade_reread
    from test_ordinary_role_headers import cold_reopen, status

    case = make_case("only paid")
    left = ["900.00", "895.00" if heads == "手续费" else "900.00"]
    raw = (f"账号,交易时间,支出金额,{heads},账户余额,对方账号\n" + "".join(
        f"6200990000000000001,2024-03-0{n + 1} 10:00:00,{amount},{cells[1 - n]},{left[n]},6000990000000000011\n" for n, amount in enumerate(("100.00", "0.00")))).encode()
    _formerly(monkeypatch, client, case, raw)
    before = _money(database, case)
    cold_reopen(database)
    upgrade_reread.run_pending()
    [held] = status(client, case)["needs_review"]
    assert held["reason"] == "reread_zero_rows_wait" and _money(database, case) == before


def test_every_way_the_reader_takes_a_sum_holds_a_zero_row():
    for heading in ("支出费用", "费用", "交易额度", "支付额度", "支出现额", "支出数量", "提现金额", "退税款", "出口退税额", "返还费用", "减免费用", "其他费用", "服务费支出", "手续费支出", "流水(元)", "交易流水(元)", "栏位9", "Unnamed: 12"):
        for cell in ("100.00", "4E+1", "1E+05", "1.5E3", "1234567890123", "HK$40", "US$40", "RMB:40"):
            raw = f"账号,交易日期,收入金额,{heading},对方账号\n6200990000000000001,2024-03-01,0.00,{cell},6000990000000000011\n6200990000000000001,2024-03-02,40.00,,6000990000000000012\n".encode()
            assert read(raw)["stats"]["reason_counts"] == {"transaction_valid": 1, "missing_amount": 1}, (heading, cell)
    for heading in ("科目", "行次", "存期", "累计金额", "日累计", "余额2"):
        raw = f"账号,交易日期,收入金额,{heading},对方账号\n6200990000000000001,2024-03-01,0.00,100.00,6000990000000000011\n6200990000000000001,2024-03-02,40.00,,6000990000000000012\n".encode()
        assert read(raw)["stats"]["reason_counts"] == {"transaction_valid": 1, "zero_amount": 1}, heading


_BESIDE = ("日元 港元 英镑 韩元 泰铢 新台币 澳元 加元 新元 瑞郎 卢布 欧 美金 人民币 JPY GBP AUD CAD SGD CHF KRW THB TWD RUB CNH yuan").split()
_PAYS = "付 收 支 存 取 扣 退 还 汇 转 消费 充值 提现 合计 工资".split()


@pytest.mark.parametrize("cell", [*(f"100{word}" for word in _BESIDE), *(f"{word}100" for word in _BESIDE), *(f"{word}40" for word in _PAYS),
                                  "RM40", "40 out", "40 in", "一百", "壹佰", "四十", "肆拾", "壹仟贰佰", "支出四十", "五元", "40元0角", "D40.00", "贷40", "1.250,00", "¥四十", "40/USD", "40½",
                                  *"USD(100) 金额(元)100 支出，40 支出了40 金额是100 100(美元) 100[JPY] JPY/100 付(40) (付)40 付/40 退税40 利息5 房租4000 净额40".split(),
                                  *"40已付 40余元 40多元 1万2千 四十整 4.000,00 DR40 100克朗 工资：5,000".split(), "received 40", "40 dollars", "Rs. 40", "deposit 40",
                                  *("转账一百 提现四十 工资五千 共计一百 港币一百 一百美元 收款一百二十 支付宝一百 40yen 40won 40usdt 100代扣 40年费 30月租 刷卡100 "
                                    "充值卡100 0/40 40/0 withdrawal40").split()])
def test_a_whole_sum_beside_a_currency_or_in_words_is_a_sum(cell):
    from app import table_import

    assert table_import._writes_a_sum(cell)


@pytest.mark.parametrize("cell", "二维码收款 第三方收款 一般存款账户 一次性收款 统一付款 万达收款 百货款 三角区 一网通转入 3月款 10元店 一类户 三方 支付0元 0日元 二 "
                                 "支付2024010112345678 转账6222024000000000000 尾号6222支付宝 POS消费001 共2笔 共3人 存3个月 7-11消费 贷1号 40pcs 5min "
                                 "30day 万一 万元户 三元桥 零元 A40 T6222 2024-01-02 10.0.0.1 第3期 No.12 尾号0017转入 T+1到账 卡1转卡2 三元桥支付 三角洲消费 24小时 手机13800000000 柜员12 1.0版 第一百".split())
def test_a_word_with_a_numeral_in_it_is_no_sum(cell):
    from app import table_import

    assert not table_import._writes_a_sum(cell)


@pytest.mark.parametrize("heading", "转账费 汇费 取现费 提现费 跨行费 支付手续费 消费手续费 还款手续费 转账限额 累计金额 日累计 本年累计额 透支额度 交易限额 份额 单价 积分".split())
def test_the_fee_of_a_payment_is_no_payment(heading):
    from app import table_import

    assert table_import._names_no_money(heading)


@pytest.mark.parametrize("heading", "代发累计额 利息累计 用款累计 收入累计金额 本次数 本期数 当期数 当次数 上期数".split())
def test_a_total_that_names_a_payment_and_this_times_figure_may_be_one(heading):
    from app import table_import

    assert not table_import._names_no_money(heading)


@pytest.mark.parametrize("heading", ["收款码", "付款码", "二维码", "交易码", "流水号", "客户类型"])
@pytest.mark.parametrize("cell,waits", [("100.00", 1), ("1,250.00", 1), ("1.250,00", 1), ("¥40.00", 1), ("￥40", 1), ("0.00", 0), ("100", 0), ("12.5", 0), ("A1.00", 0)])
def test_a_code_with_cents_or_a_currency_sign_holds_a_zero_row(heading, cell, waits):
    cell = f'"{cell}"'
    raw = (f"账号,交易日期,收入金额,{heading},对方账号\n6200990000000000001,2024-03-01,0.00,{cell},6000990000000000011\n"
           "6200990000000000001,2024-03-02,5.00,7,6000990000000000011\n").encode()
    plan = table_import.parse(io.BytesIO(raw), suffix=".csv", _structure_reading=True, _amount_sign=True)
    assert plan["stats"]["reason_counts"].get("missing_amount", 0) == waits


@pytest.mark.parametrize("heading", ["账户余额", "手续费", "单笔限额"])
def test_a_balance_a_fee_or_a_limit_holds_no_zero_row(heading):
    raw = f"账号,交易日期,收入金额,{heading},对方账号\n6200990000000000001,2024-03-01,0.00,100.00,6000990000000000011\n".encode()
    plan = table_import.parse(io.BytesIO(raw), suffix=".csv", _structure_reading=True, _amount_sign=True)
    assert not plan["stats"]["reason_counts"].get("missing_amount", 0)


@pytest.mark.parametrize("cell, holds", [*((cell, True) for cell in (
    "CNY 40.00", "40.00 CNY", "40 000", "1'250.00", "1\u2019250.00", "¥四十", "40/USD", "USD/40", "40\u00a0000", "40\u202f000,50", "CNY 1 250", "￥ 40", "40 元", "HK$ 40", "1.5E3", "一百元")),
    *((cell, False) for cell in ("40", "0001 02", "0001", "CNY01", "CNY", "6222 0240 0000", "A1.00", "0.00", "CNY 0", "2024 001 002", "3 12", "102345"))])
def test_what_a_cell_under_a_code_heading_says(cell, holds):
    from app import table_import

    assert table_import._sum_under_a_code(cell) is holds


@pytest.mark.parametrize("heading, cell, waits", [
    *(("某栏", cell, True) for cell in ("柒美元", "柒港元", "付柒", "收柒", "支付柒元", "美元柒", "柒付")), *(("某栏", cell, False) for cell in ("一月付", "一次付", "第三方收款", "二维码收款")),
    *((heading, cell, True) for heading in ("支出说明", "支付备注", "支出摘要") for cell in ("支付肆拾元整", "支付40元", "付柒")),
    ("支出说明", "工资代发", False), ("备注", "支付肆拾元整", False)])
def test_a_sum_in_words_or_in_a_remark_on_the_other_side_speaks_against_a_zero(heading, cell, waits):
    raw = f"账号,交易日期,收入金额,对方账号,{heading}\n6200990000000000001,2024-03-01,0,6000990000000000011,{cell}\n6200990000000000001,2024-03-02,5.00,6000990000000000011,\n".encode()
    reasons = read(raw)["stats"]["reason_counts"]
    assert reasons["transaction_valid"] == 1 and ("zero_amount" in reasons) is not waits


def _steps(balances, clocks, newest_first=False, figure="12.00"):
    """10.00 in, 0.00 with a figure under 说明, 10.00 out, 5.00 in; the balances printed after each."""
    import csv
    rows = [["10.00", "收", "a"], ["0.00", "收", figure], ["10.00", "付", "a"], ["5.00", "收", "b"]]
    rows = [[clock, "6200990000000000001", amount, way, balance, "6200880000000000019", said]
            for clock, (amount, way, said), balance in zip(clocks, rows, balances)]
    out = io.StringIO()
    csv.writer(out).writerows([["交易时间", "本方账号", "交易金额", "收付标志", "余额", "对方账号", "说明"], *(rows[::-1] if newest_first else rows)])
    plan = table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    return len(plan["rows"]), [record["reason_code"] for record in plan["records"] if record["disposition"] != "accepted"]


CLOCKS = {"clocks": [f"2026-05-01 08:01:0{n}" for n in range(1, 5)], "one second": ["2026-05-01 08:01:01"] * 4, "days only": ["2026-05-01"] * 4}


@pytest.mark.parametrize("newest_first", [False, True])
@pytest.mark.parametrize("clocks", CLOCKS)
@pytest.mark.parametrize("balances, waits", [
    (["110.00", "110.00", "100.00", "105.00"], False), (["110.00", "", "100.00", "105.00"], False), (["", "", "", ""], False),
    (["110.00", "98.00", "88.00", "93.00"], True),  # By the figure of a remark, which proves nothing of its own.
    (["110.00", "97.50", "87.50", "92.50"], True), (["110.00", "130.00", "120.00", "125.00"], True)])
def test_a_zero_beside_which_the_balance_moves_waits(balances, waits, clocks, newest_first):
    """The coordinator's ruling of 2026-12-29: a zero row passes only where the balance stays, or none is printed."""
    assert _steps(balances, CLOCKS[clocks], newest_first) == (3, ["missing_amount" if waits else "zero_amount"])


def test_a_missing_payment_beside_a_zero_row_makes_it_wait_only_on_its_own_side():
    # The step is above the zero row: a payment is missing there, or the zero row moved it.
    assert _steps(["110.00", "60.00", "50.00", "55.00"], CLOCKS["clocks"], figure="") == (3, ["missing_amount"])
    # It is below: the balance of the zero row is the one before it.
    assert _steps(["110.00", "110.00", "50.00", "55.00"], CLOCKS["clocks"], figure="") == (3, ["zero_amount"])
    # 0.00 beside 0.00 stands for no balance where the payments go on across it, and for a balance where they don't.
    assert _steps(["110.00", "0.00", "100.00", "105.00"], CLOCKS["clocks"]) == (3, ["zero_amount"])
    assert _steps(["110.00", "0.00", "88.00", "93.00"], CLOCKS["clocks"]) == (3, ["missing_amount"])
    assert _steps(["110.00", "0.00", "-10.00", "-5.00"], CLOCKS["clocks"]) == (3, ["missing_amount"])
    # A clock out of order beside balances that go on as the rows stand.
    odd = ["2026-05-01 08:01:01", "2026-05-20 08:01:01", "2026-05-01 08:01:03", "2026-05-01 08:01:04"]
    assert _steps(["110.00", "110.00", "100.00", "105.00"], odd) == (3, ["zero_amount"])
    assert _steps(["110.00", "98.00", "88.00", "93.00"], odd) == (3, ["missing_amount"])


def _book(rows):
    """[(clock, amount, way, balance)] of one account; the reasons of the rows that do not count."""
    lines = ["交易时间,本方账号,交易金额,收付标志,余额,对方账号", *(f"{clock},6200990000000000001,{amount},{way},{balance},6200880000000000019" for clock, amount, way, balance in rows)]
    plan = table_import.parse(io.BytesIO("\n".join(lines).encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    return len(plan["rows"]), [record["reason_code"] for record in plan["records"] if record["disposition"] != "accepted"]


def test_a_lost_sum_waits_where_the_clock_of_its_row_is_out_of_order():
    """Review of 50d4969b: the step was taken for the row the clock calls the later one, though that row's payment does not make it."""
    ways = [("10.00", "收"), ("7.00", "付"), ("0.00", "付"), ("5.00", "收"), ("3.00", "付"), ("8.00", "收")]
    for lost, reason in ((31, "missing_amount"), (0, "zero_amount")):
        balance, rows = 100, []
        for number, (amount, way) in enumerate(ways):
            balance += (1 if way == "收" else -1) * int(Decimal(amount)) - (lost if number == 2 else 0)
            rows.append([f"2026-05-01 08:0{number}:00", amount, way, f"{balance}.00"])
        rows[1][0], rows[2][0] = rows[2][0], rows[1][0]
        assert _book(rows) == (5, [reason])


def test_balances_that_are_not_those_of_the_payments_beside_them_hold_no_zero_row():
    """Two sub-accounts by turns: no step is explained by a payment beside it."""
    held, rows = [1000, 50000], []
    for number in range(12):
        amount = 0 if number in (5, 8) else 11 + 3 * number
        held[number % 2] += amount
        rows.append((f"2026-05-01 08:{number:02d}:00", f"{amount}.00", "收", f"{held[number % 2]}.00"))
    assert _book(rows) == (10, ["zero_amount"] * 2)
