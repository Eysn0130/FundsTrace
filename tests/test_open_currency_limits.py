"""What names an open currency and what does not, how it is asked about, and that older readings stand as they were."""
import io
import json
import time

from openpyxl import Workbook
import pytest

from app import account_identity, source_ledger, table_amount_sign, table_import, table_structure_reading, unit_statement_reading
from app.services import cases
from test_card_ledger_direction import _csv, _import
from test_cross_source_support import register
from test_folder_evidence import accepted, account, table

OWN, OTHER = "6222000000000018", "6222000000000026"
HEAD = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种", "账户币种"]


def _row(flag="借", currency="人民币", account="", day=2, amount="50.00"):
    return [f"2024-01-0{day} 10:00:00", OWN, OTHER, flag, amount, currency, account]


def _read(head, *rows, above=(), **readings):
    text = "".join(",".join(line) + "\n" for line in above).encode() + _csv(head, list(rows))
    return table_import.parse(text, suffix=".csv", _ordinary_source_posting=True, _amount_sign=True,
                              **{"_structure_reading": True, **readings})


def _booked(plan):
    return [(str(row["amount"]), row["currency"]) for row in plan["rows"]]


def _asked(plan):
    return [record["source_row"] for record in plan["records"] if table_amount_sign.QUESTION in record["details"]]


@pytest.mark.parametrize("cell,account,counted", [
    ("01", "人民币", "CNY"), ("XX", "美元", "USD"), ("韩元", "韩元", "KRW"), ("840", "美元", "USD"), ("港元户", "港币", "HKD"),
    ("840", "人民币", "USD"), ("韩元", "人民币", "KRW"), ("日币", "人民币", "JPY"), ("美钞", "人民币", "USD"),
    ("港元户", "人民币", "HKD"), ("韩元", "美元", "KRW"), ("0840", "美元", "USD"), ("0840", "人民币", "0840"),
    ("578", "人民币", "NOK"),  # The three figures of a standard currency number name it.
    *((cell, "人民币", cell) for cell in ("挪威克朗", "外币", "外汇", "非人民币", "其他币种", "美元-840", "HK$", "€", "$",
                                          "USD/CNY", "韩元(KRW)", "US", "现汇", "KZT", "USD1", "840USD", "DOLLAR", "USA", "OTHER",
                                          "NON-CNY", "XYZ", "398", "104", "012", "KZT/CNY", "人民币KZT", "人民币/坚戈", "CNY/398",
                                          "除人民币外", "不是人民币", "EX-CNY")),
    *((cell, "美元", cell) for cell in ("美元/KZT", "USD/398", "非美元", "NON-USD", "除美元外")),
    ("美元(现钞)", "人民币", "USD"), ("美元(现钞)", "美元", "USD"), ("USD/CNY", "美元", "USD/CNY"), ("A1", "人民币", "CNY"), ("未知", "人民币", "CNY"),
    ("人民币万元", "人民币", None), ("万元", "人民币", None), ("人民币万元", "美元", None)])
def test_another_column_names_no_cell_that_speaks_of_another_currency_or_writes_a_scale(cell, account, counted):
    plan = _read(HEAD, _row(currency=cell, account=account))
    assert _booked(plan) == ([("50.00", counted)] if counted else [])
    if counted not in ("CNY", "USD", "HKD", "KRW", "JPY", "NOK"):
        assert counted is None or _asked(plan) == [2]


@pytest.mark.parametrize("cell", ["840", "韩元", "美钞", "人民币万元", "578", "美元(现钞)", "外币", "€"])
def test_a_flag_or_the_heading_of_the_amount_against_the_currency_cell_waits(cell):
    """As 币种 美元 beside 借-韩元 does; 01 speaks of nothing and is named by either."""
    head = HEAD[:6]
    yuan = [*head[:4], "交易金额(人民币)", "币种"]
    for names, flag in ((head, "借-人民币"), (yuan, "借")):
        assert not _booked(_read(names, _row(flag, cell)[:6]))
        assert _booked(_read(names, _row(flag, "01")[:6])) == [("50.00", "CNY")]
    assert not _booked(_read(head, _row("借-美元", "韩元")[:6]))
    assert _booked(_read(head, _row("借-美元", "840")[:6])) == [("50.00", "USD")]


def test_a_sum_never_takes_in_the_cell_that_speaks_of_another_currency(client, make_case):
    cid = make_case("SYN-币种不点名")
    _import(client, cid, "a.csv", _csv(HEAD, [_row(day=1, amount="15.00"), _row(currency="840", account="人民币"),
                                              _row(currency="人民币万元", account="人民币", day=3)]))
    totals = {item["currency"]: item["amount"] for item in client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"]}
    assert totals["CNY"] == "15.00" and totals["USD"] == "50.00"  # 840 is the number of the dollar.


@pytest.mark.parametrize("version", [12, 13])
def test_older_readings_read_what_they_read(version):
    booked = [*HEAD[:6], "入账金额", "入账币种"]
    old = {"_structure_reading": version, "_unit_statement": 3}
    assert table_structure_reading.VERSION > 13 and unit_statement_reading.VERSION == 11
    assert _booked(_read(booked, [*_row(currency="美元", amount="10.00")[:6], "72.00", "-"], **old)) == [("10.00", "USD")]
    assert _booked(_read(booked, [*_row(currency="美元", amount="10.00")[:6], "72.00", "-"])) != [("10.00", "USD")]
    assert not _booked(_read(HEAD[:6], _row("借-人民币", "840")[:6], **old))
    assert not _booked(_read(HEAD[:6], _row("借-人民币", "01")[:6], **old))
    opposed = _read(HEAD[:6], _row("借-美元", "人民币")[:6], **old)
    assert not opposed["rows"] and not _asked(opposed) and _asked(_read(HEAD[:6], _row("借-美元", "人民币")[:6]))
    assert not _booked(_read([*HEAD[:5], "账户币种"], [*_row("借-非美元")[:5], "美元"], **old))
    assert not _booked(_read(HEAD[:6], _row("840借", "美元")[:6], **old))
    assert _booked(_read(HEAD[:6], _row("840借", "美元")[:6])) == [("50.00", "USD")]


@pytest.mark.parametrize("above", ["账号：" + OWN + " 美元", "币种：美元"])
@pytest.mark.parametrize("flag", ["借-美元", "借-韩元", "借-非美元"])
def test_a_flag_that_names_no_currency_counts_below_a_line_that_names_one(above, flag):
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额"]
    plan = _read(head, _row(flag)[:5], _row("贷", day=3)[:5], above=[[above]])
    assert _booked(plan)[-1][1] not in ("CNY", "USD") and _asked(plan)
    assert plan["records"][-1]["disposition"] == "accepted" and plan["records"][-1]["source_row"] == 4


@pytest.mark.parametrize("line", ["美元账户交易明细", "备注：美元账户", "备注：币种：美元", "备注:USD"])
def test_a_currency_named_beside_the_table_is_one_question_of_the_case(client, make_case, line):
    head, cid = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额"], make_case("SYN-表外币种")
    _import(client, cid, "a.csv", (line + "\n").encode() + _csv(head, [_row(day=day)[:5] for day in (1, 2, 3)]))
    questions = source_ledger.open_questions(int(cid))
    assert [(item["field"], item["state"], item["currency"]) for item in questions] == [("currency", "counted", "")]
    assert cases.undecided_groups(int(cid)) == [{"currency": "", "count": 1}]
    assert "1 条记录币种待判定，已照常计入" in source_ledger.question_export_note(int(cid))
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"] == [{"currency": "", "amount": "150.00"}]


def test_a_payment_s_own_remark_names_no_currency():
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "备注"]
    for words in ("美元账户", "币种：美元", "备注：美元账户"):
        assert _booked(_read(head, [*_row()[:5], words], [*_row(day=3)[:5], ""])) == [("50.00", "CNY")] * 2


def test_each_sheet_that_names_a_foreign_currency_asks_once():
    book = Workbook()
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额"]
    for number, sheet in enumerate((book.active, book.create_sheet("二"))):
        for line in (["美元账户交易明细"], head, *([row[0], OWN[:-1] + str(number), *row[2:5]] for row in (_row(day=1), _row(day=3)))):
            sheet.append(line)
    raw = io.BytesIO()
    book.save(raw)
    plan = table_import.parse(raw.getvalue(), suffix=".xlsx", _ordinary_source_posting=True, _amount_sign=True, _structure_reading=True)
    assert [row["currency"] for row in plan["rows"]] == [""] * 4 and _asked(plan) == [3, 3]


def _plain(*lines):
    width = max(map(len, lines))
    return table_import.parse("\n".join(",".join([*line, *[""] * (width - len(line))]) for line in lines).encode(), suffix=".csv",
                              _ordinary_source_posting=True, _amount_sign=True, _structure_reading=True)


PLAIN = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额"]


def _currencies(plan):
    return [row["currency"] for row in plan["rows"]]


def test_a_foreign_flag_is_seen_whatever_its_row_lacks_and_wherever_the_columns_stand():
    near, far = _row(day=1)[:5], _row(day=2)[:5]
    other = [["本方账号", "对方账号", "交易时间", "收付标志", "摘要", "交易金额"],
             [OWN, near[2], "2024-01-03 10:00:00", "借-美元", "货款", "50.00"], [OWN, near[2], "2024-01-04 10:00:00", "贷", "货款", "50.00"]]
    assert _currencies(_plain(PLAIN, near, far, *other))[-1] == "币种待定"
    for flag in ("借-韩元", "借-外汇"):
        plan = _plain(PLAIN, near, ["不详", OWN, near[2], flag, ""], far)
        assert _currencies(plan) == ["币种待定"] * 2 and _asked(plan)


@pytest.mark.parametrize("words", ["美元活期账户", "美元帐户", "对公美元账户", "本公司美元账户", "此账户为美元户", "美元往来户", "美元流水", "以美元计",
                                   "按美元计价", "美元(USD)", "USD(美元)", "本外币账户", "美元账户，结汇", "美元账户 利息按季结算", "美元账户；费用另计",
                                   "美元账户。收款请注明", "美元户 代发工资", "美元账户（工资户）", "美元理财账户", "学校美元账户"])
def test_a_remark_outside_the_table_is_read_as_the_words_without_its_label(words):
    rows = _row(day=1)[:5], _row(day=2)[:5]
    for lines in ([["备注：" + words], PLAIN, *rows], [["备注：", words], PLAIN, *rows], [PLAIN, *rows, ["备注：" + words]]):
        plan = _plain(*lines)
        assert _currencies(plan) == [""] * 2 and len(_asked(plan)) == 1
    for words in ("购汇美元", "美元结汇", "美元货款", "汇出 USD 100", "购汇 USD"):
        assert _currencies(_plain(["备注：" + words], PLAIN, *rows)) == ["CNY"] * 2


@pytest.mark.parametrize("column", [3, 6])
def test_an_unread_payment_s_own_words_leave_the_table_in_yuan(column):
    head = [*PLAIN[:3], "对方户名", *PLAIN[3:], "备注"]
    first, last = ([*row[:3], "合成", *row[3:5], ""] for row in (_row(day=1), _row(day=3)))
    broken = ["", OWN, first[2], "合成", "借", "见附件", ""]
    broken[column] = "美元账户"
    assert _currencies(_plain(head, first, broken, last)) == ["CNY"] * 2


def test_each_foreign_currency_of_a_sheet_asks_with_its_own_line():
    parts = [([f"{name}账户交易明细"], PLAIN, _row(day=day)[:5]) for day, name in enumerate(("美元", "港币", "美元"), 1)]
    plan = _plain(*(line for part in parts for line in part))
    assert _currencies(plan) == [""] * 3 and _asked(plan) == [3, 6]
    questions = [json.loads(record["details"][unit_statement_reading.CURRENCY_QUESTION_FIELD]) for record in plan["records"]
                 if record["details"].get(unit_statement_reading.CURRENCY_QUESTION_FIELD)]
    assert [(question["line"], question["candidates"]) for question in questions] == [(1, ["CNY", "USD"]), (4, ["CNY", "HKD"]), (7, ["CNY", "USD"])]


@pytest.mark.parametrize("line", ["打印人：李元", "经办：张美元", "制表人 王元", "客户经理：李元，电话95588", "外币业务请咨询95588", "本对账单不含外币账户",
                                  "USD/CNY 7.10", "备注：购汇美元"])
def test_a_footer_in_the_column_of_the_flags_is_no_flag(line):
    rows = [[flag, f"2024-01-0{day} 10:00:00", OWN, OTHER, "50.00"] for day, flag in enumerate("借贷", 1)]
    assert _currencies(_plain(["借贷标志", "交易时间", "本方账号", "对方账号", "交易金额"], *rows, [line])) == ["CNY"] * 2


@pytest.mark.parametrize("amount", ["US$50.00", "USD 50.00", "€50.00"])
def test_an_unread_payment_s_foreign_amount_keeps_the_table_open(amount):
    rows = _row(day=1)[:5], ["", OWN, OTHER, "借", amount], _row(day=3)[:5]
    plan = _plain(PLAIN, *rows)
    assert _currencies(plan) == [""] * 2 and _asked(plan)


@pytest.mark.parametrize("first,then", [("韩元账户交易明细", "泰铢账户交易明细"), ("币种：XYZ", "币种：ABC")])
def test_two_currencies_without_a_code_ask_apart(first, then):
    plan = _plain([first], PLAIN, _row(day=1)[:5], [then], PLAIN, _row(day=2)[:5])
    assert _currencies(plan) == [""] * 2 and _asked(plan) == [3, 6]


@pytest.mark.parametrize("words", ["美元收款账户", "美元账户、结汇", "美元账户(结汇)", "美元贷款账户", "结售汇美元账户", "美元账户利息按季结算", "转入美元账户",
                                   "美元(现汇)", "账户为美元", "该账户为美元", "全部为美元", "日币账户", "美元卡", "本账户可结汇美元", "可疑交易美元账户明细", "可疑交易报告(美元账户)", "能源集团美元账户明细",
                                   "可结汇美元账户", "支持结汇的美元账户", "如有疑问以上金额均为美元", "2024年1月31日币种美元",
                                   "对公美金账户交易明细", "2024年美金账户明细", "2024年1月至3月美金账户明细", "离岸美金账户明细", "一般账户美金明细", "人民币美金账户明细",
                                   "美金外汇账户明细", "美金资本金账户明细", "加元待核查账户明细", "本公司美金账户", "合成银行加元账户明细", "加币账户明细", "公司港纸流水", "瑞郎账户明细", "可兑换美元账户明细", "可兑换美元存款对账单", "支持美元账户明细", "支持人民币、美元账户明细", "支持多币种美元账户明细",
                                   "可使用美元卡交易明细", "可使用美元信用卡对账单", "支持人民币、美元",
                                   "支持人民币、美元账户 交易明细", "合成银行 支持人民币、美元账户 对账单", "支持人民币、美元账户", "账户类型 支持人民币、美元账户",
                                   "可使用美元信用卡", "可使用美元信用卡 对账单", "产品名称 支持人民币、美元信用卡", "账户性质 支持美元结算账户", "支持美元结算账户",
                                   "可兑换美元账户", "可兑换美元账户 明细", "支持美元账户 交易明细", "账户类型 可兑换美元账户", "可开立美元账户 明细",
                                   "本对账单为美元", "如需美元账户对账单请到柜台打印 本对账单为美元"])
def test_a_line_outside_the_table_that_names_a_foreign_account_is_always_asked_about(words):
    rows = _row(day=1)[:5], _row(day=2)[:5]
    for text in (words, "备注：" + words):
        for lines in ([[text], PLAIN, *rows], [PLAIN, *rows, [text]]):
            plan = _plain(*lines)
            assert _currencies(plan) == [""] * 2 and len(_asked(plan)) == 1, text


@pytest.mark.parametrize("words", ["可结汇", "支持外币", "本行支持外币账户", "支持美元账户结汇", "可办理美元结汇", "可开立美元账户", "如需开通美元账户请联系客户经理", "温馨提示：如需美元账户明细请到柜台打印",
                                   "如需美元账户对账单请联系柜台", "如需打印美元账户对账单请到柜台", "支持外币现钞存取", "可申请外币信用卡",
                                   "您可以通过手机银行查询外币账户", "本行可提供美元、港币等外币存款服务", "支持人民币、美元等多币种结算",
                                   "可开立人民币及外币账户", "如有美元存款需求请联系客户经理", "本行可提供美元账户对账单", "可打印美元账户对账单请到柜台",
                                   "支持人民币、美元、欧元、港币、日元、英镑、澳元、加元、新加坡元、瑞士法郎、新西兰元、卢布等多币种结算",
                                   "本对账单所列汇率为美元兑人民币", "支持加元账户", "罗美金账户明细", "王瑞郎账户明细", "户名：新币科技", "本对账单不为美元",
                                   "外币业务请咨询95588", "本对账单不含外币账户", "购汇美元", "美元兑人民币汇率7.10"])
def test_what_a_bank_offers_in_other_currencies_leaves_the_table_in_yuan(words):
    rows = _row(day=1)[:5], _row(day=2)[:5]
    for text in (words, "备注：" + words):
        for lines in ([[text], PLAIN, *rows], [PLAIN, *rows, [text]]):
            assert _currencies(_plain(*lines)) == ["CNY"] * 2, text


@pytest.mark.parametrize("cells,name", [(["007731"], ""), (["A0012", "转账"], ""), (["合成乙", "007731"], "合成乙"), (["合成乙"], "合成乙")])
def test_a_teller_s_number_moved_under_the_name_names_nobody(cells, name):
    head = ["交易时间", "本方账号", "收付标志", "交易金额", "余额", "对方账号", "对方户名", "柜员号", "摘要"]
    rows = [[f"2024-01-0{day} 10:00:00", OWN, "收", "10.00", f"{day}0.00", OTHER, "合成乙", teller, "转账"]
            for day, teller in enumerate(("A0012", "A0012", "007731"), 1)]
    last = ["2024-01-04 10:00:00", OWN, "收", "10.00", "40.00", OTHER, *cells]
    text = "\n".join(",".join(line) for line in (head, *rows, last)) + "\n"
    plan = table_import.parse(text.encode(), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True, _structure_reading=True)
    assert [row["payer_name"] for row in plan["rows"]] == ["合成乙"] * 3 + [name]
    assert (plan["rows"][-1]["payer_account"], str(plan["rows"][-1]["amount"])) == (OTHER, "10.00")


def test_a_long_list_of_currencies_is_read_at_once():
    started = time.monotonic()
    for word in ("外币、", "美元外币", "人民币外币", "人民币、多币种、外币、", "人民币、美元、"):
        for start in ("支持", "如需", "可以通过手机银行查询"):
            table_import._without_guidance(start + word * 300 + "甲")
    assert time.monotonic() - started < 20


TWICE = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "余额", "币种", "交易流水号"]


def _posting(own, currency):
    return ["2026-01-06 10:00:02", own, "合成甲", OTHER, "合成乙", "进", "500.00", "550.00", currency, "SYN-L-20308920"]


def _check_books(client, database, cid, order, *, full):
    account_identity.ensure_all()
    assert account_identity.wait_idle(60) and account_identity.unread(int(cid)) is None
    stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
    asked = database.q_raw("select count(*) n from same_side_group_pairs where case_id=? and judged is null", [cid])[0]["n"]
    legacy = client.get("/api/stats", params={"case_id": cid}).raise_for_status().json()
    assert (legacy["flows"], legacy["amount_totals"]) == (stats["flows"], stats["amount_totals"])
    # Six receipts total 995.00 and ten payments total 335.00. Never sum through binary floats.
    rows, amount = (16, "1330.00") if full else (1, "500.00")
    confirmed, waiting = stats["certainty"]["confirmed"], stats["certainty"]["open"]
    if order == "two":
        assert (stats["flows"], asked) == ((16, 0) if full else (2, 1))
        assert stats["amount_totals"] == [{"currency": "SYN-UNREAD", "amount": amount if full else "1000.00"}]
        assert confirmed == {"cnt": 15 if full else 1, "amount_totals": [
            {"currency": "SYN-UNREAD", "count": 15 if full else 1, "amount": "830.00" if full else "500.00"}]}
        assert waiting == {"cnt": 1, "amount_totals": [{"currency": "SYN-UNREAD", "count": 1, "amount": "500.00"}]}
    else:
        assert (stats["flows"], asked) == (2 * rows, rows)
        assert stats["amount_totals"] == [{"currency": code, "amount": amount} for code in ("CNY", "SYN-UNREAD")]
        assert confirmed["cnt"] == 0 and all(item["amount"] == "0.00" for item in confirmed["amount_totals"])
        assert waiting == {"cnt": 2 * rows, "amount_totals": [
            {"currency": code, "amount": amount, "count": rows} for code in ("CNY", "SYN-UNREAD")]}


@pytest.mark.parametrize("order", ["two", "two one", "one two"])
def test_one_posting_under_two_numbers_does_not_prove_a_book(client, database, make_case, order):
    """A sheet prints the posting under two numbers in an unread currency; another prints one of them in yuan."""
    cid = make_case("两号一笔")
    books = {"two": [_posting(OWN, "SYN-UNREAD"), _posting("6222000000000901", "SYN-UNREAD")], "one": [_posting(OWN, "CNY")]}
    for name in order.split():
        register(client, cid, (f"{name}.csv", _csv(TWICE, books[name])))
    _check_books(client, database, cid, order, full=False)


@pytest.mark.parametrize("order", ["two", "two one", "one two"])
def test_a_book_under_two_numbers_counts_once_when_nobody_reads_its_currency(client, database, make_case, order):
    """A sheet prints the posting under two numbers in an unread currency; another prints one of them in yuan. The sheet lists
    enough of the book to prove that the numbers are one account's: a single row under two numbers proves nothing (2026-12-29)."""
    cid = make_case("两号一笔")

    def book(own, currency):
        rows, held = [], 50
        for n in range(16):
            way, amount = ("进", 500) if n == 0 else ("出", 11 + 3 * n) if n % 3 else ("进", 90 + n)
            held += amount if way == "进" else -amount
            rows.append([f"2026-01-{6 + n // 3:02d} {8 + n % 3 * 4 + n % 2:02d}:{n:02d}:02", own, "合成甲", f"62220000000005{10 + n % 5}", "合成" + "乙丙丁戊己"[n % 5],
                         way, f"{amount}.00", f"{held}.00", currency, f"SYN-L-{20308920 + 7919 * n}"])
        return rows
    books = {"two": [*book(OWN, "SYN-UNREAD"), *book("6222000000000901", "SYN-UNREAD")], "one": book(OWN, "CNY")}
    for name in order.split():
        register(client, cid, (f"{name}.csv", _csv(TWICE, books[name])))
    _check_books(client, database, cid, order, full=True)


@pytest.mark.parametrize("order", ["ocd", "cod", "odc", "dco"])
def test_a_ledger_printed_again_under_the_card_counts_once_beside_an_unread_currency(client, database, make_case, order):
    cid, card = make_case("账号与卡各印"), "6222000000000107"
    books = {"o": [_posting(OWN, "SYN-UNREAD")], "c": [_posting(OWN, "CNY")], "d": [_posting(card, "CNY")]}
    accepted(client, cid, [("accounts.csv", table("account", [account(number=OWN, card=card, **{"账户开户名称": "合成甲"})]))])
    for name in order:
        register(client, cid, (f"{name}.csv", _csv(TWICE, books[name])))
    stats = client.get("/api/stats", params={"case_id": cid}).json()
    assert stats["flows"] == 1 and [(t["currency"], t["amount"]) for t in stats["amount_totals"]] == [("CNY", "500.00")]


_FLAGGED = "交易时间,本方账号,对方账号,借贷标志,交易金额,余额,摘要"
_BLOCK_TITLE = "开户日期,账号,户名,账户币种,余额,,"


def _sheet_of(lines, structure=True):
    plan = table_import.parse(("\n".join(lines) + "\n").encode(), suffix=".csv", _structure_reading=structure, _amount_sign=True,
                              _auto_event_profile=True, _retain_physical_csv=True, _ordinary_source_posting=True)
    return [row["currency"] for row in plan["rows"]]


def _paid(day, flag, amount, balance, tail=""):
    return f"2026-01-0{day} 10:00:00,6222000000000001,622200000000900{day},{flag},{amount},{balance},转账{tail}"


@pytest.mark.parametrize("label", [",,,币种,,,", ",,,账户币种,,,", "户名,账号,,账户币种,,,"])
def test_a_payment_s_foreign_flag_below_a_currency_label_is_still_a_flag(label):
    assert _sheet_of([_FLAGGED, _paid(2, "贷", "100.00", "1100.00"), _paid(3, "借", "50.00", "1050.00"), label,
                      _paid(4, "贷-美元", "10.00", "1060.00"), _paid(5, "借", "20.00", "1040.00")]) == [
        "币种待定", "币种待定", "USD", "币种待定"]


def test_a_foreign_flag_below_a_second_header_row_is_still_a_flag():
    assert _sheet_of([_FLAGGED, ",,,币种,,,", _paid(4, "贷-美元", "10.00", "1060.00"), _paid(5, "借", "20.00", "1040.00")]) == [
        "USD", "币种待定"]


@pytest.mark.parametrize("currency", ["HKD", "美元"])
def test_an_account_block_in_a_foreign_currency_leaves_a_blank_currency_column_open(currency):
    assert _sheet_of([_FLAGGED + ",币种", _paid(2, "贷", "100.00", "1100.00", ","), _paid(3, "借", "50.00", "1050.00", ","),
                      _BLOCK_TITLE + ",", f"2020-01-01,6222000000000002,合成户,{currency},1000.00,,,",
                      _paid(4, "贷", "10.00", "1060.00", ","), _paid(5, "借", "20.00", "1040.00", ",")]) == ["币种待定"] * 4


@pytest.mark.parametrize("currency", ["HKD", "美元"])
@pytest.mark.parametrize("named", [True, False])
def test_payments_below_an_account_block_count_only_where_each_names_its_account(currency, named):
    """Where the account stands only above the table the block may have changed it; a further line of the block is no payment."""
    own = "6222000000000001," if named else ""
    def paid(day, amount, balance):
        return f"2026-01-0{day} 10:00:00,{own}622200000000900{day},贷,{amount},{balance},转账,"
    head = _FLAGGED if named else _FLAGGED.replace("本方账号,", "")
    block = [_BLOCK_TITLE + ",", f"2020-01-01,6222000000000002,合成户,{currency},1000.00,,,"]
    lines = ["账号：6222000000000001", head + ",币种", paid(2, "100.00", "1100.00"), paid(3, "50.00", "1150.00"), *block, paid(4, "10.00", "1160.00"), paid(5, "20.00", "1180.00")]
    # Without an account of its own no row counts in yuan, those above the block included.
    assert _sheet_of(lines) == (["币种待定"] * 4 if named else [])
    assert len(_sheet_of([*lines[:6], f"2020-01-02,6222000000000003,合成户,{currency},2000.00,,,", *lines[6:]])) == (2 if named else 0)


@pytest.mark.parametrize("structure, expected", [
    (True, ["", "", "", ""]), (14, ["币种待定", "币种待定", "CNY", "CNY"]), (13, ["CNY", "CNY"]), (12, ["CNY", "CNY"])])
def test_an_account_block_before_a_part_of_other_columns_reads_as_each_version_did(structure, expected):
    assert _sheet_of([_FLAGGED, _paid(2, "贷", "100.00", "1100.00"), _paid(3, "借", "50.00", "1050.00"),
                      _BLOCK_TITLE, "2020-01-01,6222000000000002,合成户,HKD,1000.00,,",
                      "对方账号,交易时间,借贷标志,本方账号,余额,交易金额,摘要",
                      "6222000000009004,2026-01-04 10:00:00,贷,6222000000000001,1060.00,10.00,转账",
                      "6222000000009005,2026-01-05 10:00:00,借,6222000000000001,1040.00,20.00,转账"], structure) == expected


@pytest.mark.parametrize("party,serial,counted", [(OTHER, "", 1), ("6222000000000034", "", 2), (OTHER, "SYN-L-20316839", 2)])
@pytest.mark.parametrize("unread_first", [True, False])
def test_a_print_without_a_balance_beside_an_unread_currency(client, make_case, unread_first, party, serial, counted):
    """One lacks the balance and one the currency: one posting where all else is alike, two where a party or a number differs."""
    cid, unread = make_case("缺余额"), _posting(OWN, "SYN-UNREAD")
    named = [*unread[:3], party, *unread[4:7], "", "CNY", serial or unread[9]]
    files = [("unread.csv", unread), ("named.csv", named)]
    for name, row in files if unread_first else reversed(files):
        register(client, cid, (name, _csv(TWICE, [row])))
    assert client.get("/api/stats", params={"case_id": cid}).json()["flows"] == counted


@pytest.mark.parametrize("note, currency", [
    *((f"账号：6222000000000001{said}", "") for said in ("（折美圆）", "（活美圆）", "（外美圆）", "，即美圆", "为美圆", "（美圆）")),
    ("账户类型：活美圆", ""), ("工行美金账户明细", ""), ("农发行美金账户明细", ""), ("账号：6222000000000001（代美圆）", ""), ("本户美金账户明细", ""), ("美金专户", ""),
    ("户名：张美圆", "CNY"), ("账号：6222000000000001 张美圆", "CNY"), ("本网点不进行美金交易", "CNY")])
def test_the_dollar_behind_one_character_is_open_and_a_holder_s_name_is_yuan(note, currency):
    head = "交易时间,本方账号,对方账号,收付标志,交易金额"
    paid = [f"2026-01-0{day} 10:00:00,6222000000000001,6222000000009001,出,{day}.03" for day in (1, 2)]
    assert _sheet_of([note, head, *paid]) == [currency] * 2
