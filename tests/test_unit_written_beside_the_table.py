"""A unit written beside a table and not in its headings (2026-12-29): each form but one counted plain yuan."""
import csv
import io
import json
from decimal import Decimal

import pytest

from app import table_import, unit_captions

HEAD = ["交易时间", "本方账号", "交易金额", "收付标志", "余额", "对方账号", "对方户名", "摘要"]
OWN = "6200990000000000001"
WORDS = ["万元", "千元", "百万元", "人民币万元", "萬元", "万美元", "分", "角", "USD 000s", "（万元）"]
SCALE = {"万元": "125000.00", "千元": "12500.00", "人民币万元": "125000.00", "萬元": "125000.00", "（万元）": "125000.00", "角": "1.25"}


def _rows(start=0, amount="12.50"):
    return [[f"2026-05-0{n + start} 08:01:02", OWN, amount, "收", str(100 + 12.5 * (n + start)), "6200880000000000019", "虚构甲", "货款"]
            for n in range(1, 4)]


def _plan(above=(), between=(), below=(), head=HEAD, name="a.csv", amount="12.50"):
    out = io.StringIO()
    csv.writer(out).writerows([*above, head, *_rows(amount=amount), *between, *_rows(3, amount), *below])
    return table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name=name)


def _amounts(*args, **kwargs):
    return [str(row["amount"]) for row in _plan(*args, **kwargs)["rows"]]


def _waits(*args, **kwargs):
    plan = _plan(*args, **kwargs)
    return not plan["rows"] and "unknown_unit" in {record["reason_code"] for record in plan["records"]}


BESIDE = {
    "one cell": lambda word: [[f"单位：{word}"]], "two cells": lambda word: [["单位", word]], "colon": lambda word: [["单位：", word]],
    "金额单位": lambda word: [["金额单位", word]], "behind the account": lambda word: [["账号", OWN, "单位", word]],
    "behind the currency": lambda word: [["户名", "虚构甲", "币种", "人民币", "单位", word]],
    "behind a title": lambda word: [["交易明细", "", "单位", word]], "the line below": lambda word: [["单位"], [word]],
    "均为": lambda word: [[f"单位均为{word}"]], "of this table": lambda word: [[f"本表单位{word}"]],
    "of all sums": lambda word: [[f"表内所有金额单位均为{word}"]], "of this table, two cells": lambda word: [["本表单位", word]],
    "a print date": lambda word: [[f"打印日期：2026-06-01 单位：{word}"]]}
ALONE = {
    "alone": lambda word: [[word]], "far right": lambda word: [["", "", "", "", "", "", word]],
    "brackets": lambda word: [[f"（{word.strip('（）')}）"]], "a title": lambda word: [[f"交易明细（{word.strip('（）')}）"]]}


@pytest.mark.parametrize("form", BESIDE)
@pytest.mark.parametrize("word", WORDS)
def test_the_word_beside_unit_is_the_unit_of_the_table(form, word):
    plan = _plan(BESIDE[form](word))
    if word in SCALE:
        assert [str(row["amount"]) for row in plan["rows"]] == [SCALE[word]] * 6
        assert Decimal(str(plan["rows"][0]["balance"])) == 9 * Decimal(SCALE[word])
    else:
        assert not plan["rows"]


@pytest.mark.parametrize("form", ALONE)
@pytest.mark.parametrize("word", WORDS)
def test_a_unit_without_the_word_unit_is_asked(form, word):
    assert _waits(ALONE[form](word))


@pytest.mark.parametrize("form", [*BESIDE, *ALONE])
@pytest.mark.parametrize("word", WORDS)
def test_between_the_payments_it_is_asked(form, word):
    assert _waits(between=({**BESIDE, **ALONE}[form])(word))


@pytest.mark.parametrize("form", [*BESIDE, *ALONE])
@pytest.mark.parametrize("word", ["元", "人民币元", "圆"])
def test_yuan_holds_nothing(form, word):
    lines = ({**BESIDE, **ALONE}[form])(word)
    assert _amounts(lines) == ["12.50"] * 6
    if form != "behind the currency":
        assert _amounts(between=lines) == ["12.50"] * 6


@pytest.mark.parametrize("name", ["万元.csv", "流水（万元）.csv", "单位万元.csv", "流水_万元.csv", "流水（万元）/a.csv", "流水（万美元）.csv"])
def test_a_name_asks_only_where_the_table_names_no_unit(name):
    assert _waits(name=name)
    assert _amounts([["单位：元"]], name=name) == ["12.50"] * 6
    assert _amounts(head=[f"{text}(元)" if text in {"交易金额", "余额"} else text for text in HEAD], name=name) == ["12.50"] * 6


@pytest.mark.parametrize("line", [
    "万元户补贴明细", "虚构万元科技有限公司", "注册资本 500万元", "注册资本500万元人民币", "起点金额5万元", "日累计限额 5 万元", "虚构银行分行", "角色", "部分",
    "客户经理：万元", "千元机专卖店交易明细", "单位名称：虚构万元公司", "单位均为企业", "付款单位均为虚构万元实业", "开户单位均为万科", "本单位万人"])
def test_other_words_with_the_same_letters_say_nothing(line):
    assert _amounts([[line]]) == ["12.50"] * 6
    assert _amounts(name=f"{line}.csv") == ["12.50"] * 6


@pytest.mark.parametrize("line", ["单位暂按万元计", "单位以万元计"])
def test_a_unit_in_words_of_its_own_is_asked(line):
    assert _waits([[line]]) and _waits(between=[[line]])


@pytest.mark.parametrize("cells", [["户名", "万元"], ["客户经理", "万元"], ["授信额度", "500", "万元"]])
def test_a_name_or_the_unit_of_one_figure_is_not_the_tables(cells):
    assert _amounts([cells]) == ["12.50"] * 6


@pytest.mark.parametrize("word", ["万元", "分", "角"])
def test_a_remark_states_no_unit(word):
    read = _amounts(between=[["", "", "", "", "", "", "", word]])
    assert set(read) == {"12.50"} and len(read) >= 3  # A lone 万元 may begin another table: the rows below may be asked about.


def _scaled(word):
    return [f"{text}({word})" if text in {"交易金额", "余额"} else text for text in HEAD]


def test_the_heading_and_the_line_agree_or_are_asked():
    for lines in ([["单位", "万元"]], [["交易明细（万元）"]]):
        assert _amounts(lines, head=_scaled("万元")) == ["125000.00"] * 6
        assert _amounts(lines, head=_scaled("元")) == []
        assert _amounts(lines, amount="12.50元") == []
    assert _waits([["单位", "万元"], ["金额单位：千元"]]) and _waits([["单位", "万元"], ["单位：元"]])


@pytest.mark.parametrize("lines", [[["单位", "万元"]], [["单位：万元"]], [["本表金额以万元列示"]]])
def test_the_heading_printed_again_goes_on_under_the_same_unit(lines):
    assert _amounts(lines, between=[HEAD]) == ["125000.00"] * 6
    assert _amounts([["交易明细（万元）"]], between=[HEAD]) == []


def test_each_page_may_say_its_own_unit():
    assert _amounts([["单位", "万元"]], between=[["单位", "万元"], HEAD]) == ["125000.00"] * 6
    assert _amounts([["单位", "万元"]], between=[["单位", "元"], HEAD]) == ["125000.00"] * 3 + ["12.50"] * 3
    assert _amounts([["单位", "万元"]], below=[["单位：万元"]]) == ["125000.00"] * 6


def test_the_answer_must_be_what_the_line_says():
    out = io.StringIO()
    csv.writer(out).writerows([["交易明细（万元）"], HEAD, *_rows()])

    def answered(word):
        with table_import.region_readings(units={("table.csv", 2): {3: word, 5: word}}):
            plan = table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
        return [str(row["amount"]) for row in plan["rows"]]
    assert answered("万元") == ["125000.00"] * 3 and answered("千元") == []


@pytest.mark.parametrize("line", ["USD in thousands", "USD mm", "万元（人民币）", "万円", "単位：千円", "RMB 10,000", "CNY 10K", "x1000", "×1,000"])
def test_other_scales_ask_above_the_table_and_between_the_payments(line):
    assert _waits([[line]]) and _waits(between=[[line]])


@pytest.mark.parametrize("line", ["币种：人民币 单位：元", "单位：元 币种：人民币", "币种：人民币，单位：元", "（币种：人民币 单位：元）", f"账号：{OWN} 币种：人民币 单位：元", "金额单位：元（人民币）",
                                  "虚构银行交易明细 单位：元", "2024-03-31 单位：人民币", "单位：人民币", "日期：2024-03-31 单位：RMB"])
def test_the_common_title_of_a_yuan_table_holds_nothing(line):
    assert _amounts([[line]]) == _amounts(between=[[line]]) == ["12.50"] * 6
    out = io.StringIO()
    csv.writer(out).writerows([[line], [*HEAD, "币种"], *([*row, ""] for row in _rows())])
    assert len(table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True)["rows"]) == 3


@pytest.mark.parametrize("cells", [["合计", "RMB 10,000"], ["本页合计", "CNY 1,000"], ["ABC10K"], ["编号x1000"], ["BOB000"], ["000"]])
def test_a_round_sum_and_a_code_are_no_scale(cells):
    assert _amounts(between=[cells]) == ["12.50"] * 6


@pytest.mark.parametrize("unit", ["万元", "千元"])
@pytest.mark.parametrize("line", [["2024-03-31", "{}"], ["2024-03-31", "单位", "{}"], ["", "2024-03-31", "第2页", "{}"], ["2024-03-31", "", "", "", "", "", "单位", "{}"], ["2024-03-31", "", "第2页", "单位：{}"]])
def test_a_page_head_with_a_day_and_a_unit_is_never_passed_over(line, unit):
    """Above the table, and at a page break with the heading printed again below it."""
    written = [cell.format(unit) for cell in line]
    assert "12.50" not in _amounts([written])
    assert _amounts(between=[written, HEAD])[3:].count("12.50") == 0
    yuan = [cell.format("元") for cell in line]
    assert _amounts([yuan]) == _amounts(between=[yuan, HEAD]) == ["12.50"] * 6


BLOCKS = {
    "three columns": lambda label, unit: [["账号", "户名", label], [OWN, "虚构甲", unit]],
    "four columns": lambda label, unit: [["账号", "户名", "开户行", label], [OWN, "虚构甲", "虚构银行", unit]],
    "one line": lambda label, unit: [["账号", OWN, "户名", "虚构甲", label, unit]],
    "a day and a page": lambda label, unit: [["2026-03-31", "2", label, unit]]}


@pytest.mark.parametrize("again", [False, True], ids=["no heading below", "the heading again"])
@pytest.mark.parametrize("label", ["币种", "账户币种", "货币", "单位"])
@pytest.mark.parametrize("form", BLOCKS)
def test_a_unit_as_a_value_of_a_block_between_the_payments_is_never_passed_over(form, label, again):
    for unit in ("万元", "千元"):
        assert "12.50" not in _amounts(between=[*BLOCKS[form](label, unit), *([HEAD] if again else [])])[3:]
    if label != "单位" or form != "four columns":
        assert _amounts(between=[*BLOCKS[form](label, "元"), *([HEAD] if again else [])]) == ["12.50"] * 6


@pytest.mark.parametrize("line, scale", [
    (["以万元为单位"], "125000.00"), (["注：金额以万元为单位"], "125000.00"), (["Unit: thousand yuan"], "12500.00"), (["Unit", "thousand yuan"], "12500.00"),
    (["单位", "W"], None), (["单位", "K"], None), (["单位：", "W"], None), (["Unit: RMB 10,000"], None), (["Unit: 10,000 yuan"], None),
    (["Amount unit: 10,000 yuan"], None), (["Expressed in thousands of RMB"], None), (["Unit: RMB'000"], None), (["单位：千万"], None)])
def test_a_scale_beside_the_word_unit_is_read_or_asked(line, scale):
    """The review of d2cfd8b2: each of the lower ones, and three of the upper, counted plain yuan."""
    assert _amounts([line]) == [scale] * 6 if scale else _waits([line])
    assert _waits(between=[line]) or not _plan(between=[line])["rows"]


@pytest.mark.parametrize("line", [["授信额度（万元）", "500"], ["可用额度(万元)", "1,200.50"], ["Unit: yuan"], ["以元为单位"], ["Unit price 1,000"], ["Unit 1000, Tower B"],
                                  ["打印单位", "0001"], ["Units 3000"], ["本行以客户为单位提供服务"], ["单位", "虚构公司", "10,000"], ["角色", "角"], ["单位 元 角 分"]])
def test_the_unit_of_one_figure_and_other_units_hold_nothing(line):
    assert _amounts([line]) == ["12.50"] * 6


NOTES = {"one cell": [["说明"], ["单位：万元"]], "two cells": [["单位", "万元"]], "a sentence": [["本表金额以万元列示"]], "yuan": [["单位：元"]], "other words": [["说明"], ["虚构万家公司"]],
         "one figure": [["授信额度（万元）", "500"]]}


def _book(note, table_first, own=()):
    import openpyxl
    book, held = openpyxl.Workbook(), io.BytesIO()
    sheets = [("说明", note), ("流水", [*own, HEAD, *_rows()])]
    for at, (name, lines) in enumerate(sheets[::-1] if table_first else sheets):
        page = book.create_sheet(name, at)
        for line in lines:
            page.append(line)
    del book["Sheet"]
    book.save(held)
    return held.getvalue()


@pytest.mark.parametrize("table_first", [False, True])
@pytest.mark.parametrize("form", NOTES)
def test_a_unit_on_a_sheet_of_its_own_asks_and_never_multiplies(form, table_first):
    plan = table_import.parse(io.BytesIO(_book(NOTES[form], table_first)), suffix=".xlsx", _structure_reading=True, _amount_sign=True, _source_name="a.xlsx")
    assert [str(row["amount"]) for row in plan["rows"]] == ([] if form in {"one cell", "two cells", "a sentence"} else ["12.50"] * 3)
    if form == "one cell":  # A table that names its own unit needs no answer.
        plan = table_import.parse(io.BytesIO(_book(NOTES[form], table_first, [["单位：元"]])), suffix=".xlsx", _structure_reading=True, _amount_sign=True, _source_name="a.xlsx")
        assert [str(row["amount"]) for row in plan["rows"]] == ["12.50"] * 3


@pytest.mark.parametrize("name", ["说明.csv", "说明.txt", "说明.xlsx"])
@pytest.mark.parametrize("form", NOTES)
def test_a_unit_in_another_file_of_the_package_asks(client, make_case, form, name):
    import zipfile
    if form in {"other words", "one figure"} and name.endswith("xlsx"):
        pytest.skip("as in the csv")
    raw = io.StringIO()
    csv.writer(raw).writerows([HEAD, *_rows()])
    if name.endswith("xlsx"):
        import openpyxl
        book, held = openpyxl.Workbook(), io.BytesIO()
        for line in NOTES[form]:
            book.active.append(line)
        book.save(held)
        note = held.getvalue()
    else:
        note = "\n".join(",".join(line) for line in NOTES[form]).encode()
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w") as bundle:
        bundle.writestr("流水.csv", raw.getvalue().encode())
        bundle.writestr(name, note)
    response = client.post(f"/api/v1/cases/{make_case('Synthetic units')}/imports/preview", files={"file": ("包.zip", held.getvalue())})
    assert response.status_code == 200, response.text
    amounts = [row["amount"] for row in response.json()["preview"]]
    assert len(amounts) == (0 if form in {"one cell", "two cells", "a sentence"} else 3) and "125000.00" not in map(str, amounts)


def _two_sheets(first, second, turned, names=("一", "二")):
    import openpyxl
    book, held = openpyxl.Workbook(), io.BytesIO()
    for name, lines in list(zip(names, (first, second)))[::-1 if turned else 1]:
        page = book.create_sheet(name)
        for line in lines:
            page.append(line)
    del book["Sheet"]
    book.save(held)
    plan = table_import.parse(io.BytesIO(held.getvalue()), suffix=".xlsx", _structure_reading=True, _amount_sign=True, _source_name="a.xlsx")
    asked = [json.loads(record["details"]["amount_sign_question"]) for record in plan["records"] if "amount_sign_question" in record["details"]]
    return sorted(str(row["amount"]) for row in plan["rows"]), [question for question in asked if question["field"] == "unit"]


@pytest.mark.parametrize("turned", [False, True], ids=["the named one first", "the named one second"])
def test_a_sheet_beside_one_that_names_its_unit_counts_and_is_asked_about_once(turned):
    first, second = [["单位：万元"], HEAD, *_rows()], [["账号", OWN], HEAD, *_rows(3)]
    amounts, asked = _two_sheets(first, second, turned)
    assert amounts == ["12.50"] * 3 + ["125000.00"] * 3 and len(asked) == 1
    assert "「一」第 1 行写明单位是万元" in asked[0]["reason"] and asked[0]["candidates"] == ["万元", "元"]


@pytest.mark.parametrize("turned", [False, True], ids=["the named one first", "the named one second"])
@pytest.mark.parametrize("second", [
    [[*HEAD[:2], "金额(元)", *HEAD[3:]], *_rows(3)], [["单位：元"], HEAD, *_rows(3)], [["单位", "元"], HEAD, *_rows(3)],
    [HEAD, *_rows(3), ["单位：元"]], [["单位：万元"], HEAD, *_rows(3)], [["姓名", "电话"], ["虚构甲", "000"]], [["说明"], ["以实际为准"]]],
    ids=["in the heading", "above", "beside", "below the payments", "the same unit", "a list of names", "words"])
def test_a_sheet_that_names_its_unit_or_holds_no_payments_asks_nothing(second, turned):
    amounts, asked = _two_sheets([["单位：万元"], HEAD, *_rows()], second, turned)
    assert not asked and amounts.count("125000.00") == (6 if second[0] == ["单位：万元"] else 3)
    assert amounts.count("12.50") == (3 if len(second) > 3 and second[0] != ["单位：万元"] else 0)


def test_a_sheet_whose_name_says_yuan_asks_nothing():
    assert _two_sheets([["单位：万元"], HEAD, *_rows()], [HEAD, *_rows(3)], False, ("一", "流水(元)")) == (["12.50"] * 3 + ["125000.00"] * 3, [])


@pytest.mark.parametrize("line", [["手续费单位：元"], ["余额单位：元"], ["注册资本（元）：1000"], ["额度(元)", "5000"]])
def test_yuan_said_of_another_figure_does_not_settle_the_payments(line):
    for second in ([line, HEAD, *_rows(3)], [HEAD, *_rows(3), line]):
        amounts, asked = _two_sheets([["单位：万元"], HEAD, *_rows()], second, False)
        assert len(asked) == 1 and amounts.count("12.50") == 3


def test_yuan_in_the_remark_of_one_payment_does_not_settle_the_others():
    rows = _rows(3)
    rows[1][-1] = "单位：元"
    amounts, asked = _two_sheets([["单位：万元"], HEAD, *_rows()], [HEAD, *rows], False)
    assert len(asked) == 1 and amounts.count("12.50") == 3


@pytest.mark.parametrize("line", [["手续费（单位：元）", "5"], ["余额单位", "元"]])
def test_payments_beside_a_unit_nobody_can_place_wait_in_sight(line):
    amounts, _asked = _two_sheets([["单位：万元"], HEAD, *_rows()], [line, HEAD, *_rows(3)], False)
    assert amounts == ["125000.00"] * 3  # The other three wait with the question about their unit (unknown_unit).


@pytest.mark.parametrize("line", [["本表金额单位均为人民币元"], ["虚构公司流水（单位：元）"], ["币种：人民币 单位：元"], ["注：交易金额单位为元"], ["金额单位", "元"], ["单位", "人民币"], ["单位：人民币"], ["Unit: CNY"]])
def test_yuan_said_of_the_payments_asks_nothing(line):
    assert _two_sheets([["单位：万元"], HEAD, *_rows()], [line, HEAD, *_rows(3)], False)[1] == []


def test_two_sheets_without_a_unit_ask_nothing():
    assert _two_sheets([HEAD, *_rows()], [HEAD, *_rows(3)], False) == (["12.50"] * 6, [])
    assert _two_sheets([["单位：元"], HEAD, *_rows()], [HEAD, *_rows(3)], False) == (["12.50"] * 6, [])


def test_a_case_with_the_question_about_the_unit_opens_again_from_its_package(client, make_case):
    import openpyxl
    from test_automatic_table_import import preview
    from test_folder_evidence import complete

    from app import db
    from app.case_packages import export_package, import_package
    book, held = openpyxl.Workbook(), io.BytesIO()
    for name, lines in [("一", [["单位：万元"], HEAD, *_rows()]), ("二", [HEAD, *_rows(3)])]:
        page = book.create_sheet(name)
        for line in lines:
            page.append(line)
    del book["Sheet"]
    book.save(held)
    case = make_case()
    view = preview(client, case, held.getvalue(), "a.xlsx")
    complete(client, case, view, ready=True, timeout=60)
    restored = import_package(export_package(case)[0])["case_id"]
    count = "select sum(amount) s, count(*) n from flows where case_id=?"
    assert db.q_raw(count, [restored]) == db.q_raw(count, [case]) and db.q_raw(count, [case])[0]["n"] == 6
    from app import source_ledger
    for number in (case, restored):  # The dot of the counted payment says what is asked.
        noted = [text for row in db.q_raw("select id from flows where case_id=? order by id", [number])
                 if (text := source_ledger._question_note(number, row["id"]))]
        assert len(noted) == 1 and "写明单位是万元" in noted[0] and "规则未能认定金额单位" in noted[0] and "已照常计入" in noted[0]


@pytest.mark.parametrize("line", [
    "金额单位：元，尾数三位省略", "单位：元（尾数三位省略）", "单位：元 尾数三位省略", "尾数三位省略", "单位：人民币元，本表金额非元",
    "金额单位：分，余额单位：元", "单位：万元；余额单位：元", "单位：元，已乘1000", "单位：元；余额以万元计"])
def test_a_caption_that_says_more_than_its_unit_is_asked_about(line):
    """The wider run of 2026-12-29: 单位：元 at its head let the rest of the line pass, and the rows counted."""
    assert _waits([[line]]) and _waits(between=[[line]])


@pytest.mark.parametrize("line", [
    "单位：元，余额单位：元", "单位：元（人民币）", "单位：元，合计：1,200.00元", "单位：元 户名：虚构万元店", "单位：元 第1页",
    "单位：元 单位名称：虚构公司", "单位：元 保留两位小数"])
def test_a_caption_beside_other_facts_asks_nothing(line):
    assert _amounts([[line]]) == ["12.50"] * 6


@pytest.mark.parametrize("line", [
    "单位：元，省略后三位", "单位：元 (000省略)", "单位：元，千位以下省略", "单位：元，000", "单位：元，千", "单位：万元/元", "单位：分（元）",
    "单位：元，金额栏为分", "单位：元，金额以分表示", "单位：元，末两位为分", "单位：元，金额不含小数点", "币种：人民币 单位：元 倍数：1000",
    "单位：元 换算系数：1000", "单位：元 数量级：千"])
def test_a_second_unit_or_a_reservation_in_other_words_is_asked_about(line):
    assert _waits([[line]]) and _waits(between=[[line]])


@pytest.mark.parametrize("line", [
    "编制单位：虚构公司 单位：元", "编制单位：虚构公司 2024年3月 单位：元", "单位：元 开户单位：虚构公司", "单位：虚构公司 单位：元",
    "单位：元 开户行：万元路支行", "单位：元 流水号：SYN000", "单位：元 贷款金额：100万元", "单位：元 查询金额：0-100000", "单位：元 页码：1/1000",
    "单位：元 利息以实际天数计", "单位：元 日期以记账日计"])
def test_a_caption_beside_a_company_or_a_sum_asks_nothing(line):
    assert _amounts([[line]]) == ["12.50"] * 6


def _asked_units(plan):
    questions = [json.loads(record["details"]["amount_sign_question"]) for record in plan["records"] if "amount_sign_question" in record["details"]]
    return [question["reason"] for question in questions if question["field"] == "unit"]


@pytest.mark.parametrize("unit, amount", [("元", "12.50"), ("万元", "125000.00")])
@pytest.mark.parametrize("beside", [["{} 各数另行放大"], ["{}，按惯例折算"], ["各数另行放大 {}"], ["{}", "各数另行放大"], ["明细 各数另行放大 {}"],
                                    ["{} 1:1000"], ["{} 1000"], ["{} 备注：见附注"], ["{} 张三"], ["户名", "虚构甲", "{}", "见附注"], ["{} 折算金额：1000"]],
                         ids=lambda cells: "|".join(cells))
def test_what_nobody_can_read_beside_a_unit_counts_and_is_asked_about_once(beside, unit, amount):
    """The coordinator's ruling of 2026-12-29: no list of dangerous words is ever complete. What the closed list does not
    know as harmless counts in the unit the line states, and one question says so."""
    plan = _plan([[text.format(f"单位：{unit}") for text in beside]])
    assert [str(row["amount"]) for row in plan["rows"]] == [amount] * 6
    asked = _asked_units(plan)
    assert len(asked) == 1 and f"写明单位是{unit}" in asked[0] and f"已按{unit}计入" in asked[0]


@pytest.mark.parametrize("line", [
    ["{}"], ["币种：人民币 {}"], ["打印日期：2024-01-01 10:20:30 {}"], ["户名：张三 账号：6222000000000001 {} 第1页"], ["虚构银行交易明细 {}"],
    ["2024年1月1日至2024年3月31日 {}"], ["借方合计：1,000.00 贷方合计：20.00 {}"], ["{} 期末余额： 100.00"], ["户名", "张三", "{}"],
    ["{}", "", "第1页"], ["制表人：李四", "{}"], ["编制单位：虚构公司 2024年3月 {}"], ["单位：虚构公司 {}"], ["{} 开户行：万元路支行"], ["{} 页码：1/1000"],
    ["{}", "会计期间：2024年1月"], ["{} 合计 23 笔"], ["{}", "合计23笔"], ["{}（精确到分）"]],
    ids=lambda cells: "|".join(cells))
def test_what_is_known_beside_a_unit_asks_nothing(line):
    for unit, amount in (("元", "12.50"), ("万元", "125000.00")):
        plan = _plan([[text.format(f"单位：{unit}") for text in line]])
        assert [str(row["amount"]) for row in plan["rows"]] == [amount] * 6 and not _asked_units(plan)


@pytest.mark.parametrize("line, amount", [("单位；万元", "125000.00"), ("单位;千元", "12500.00"), ("单位；元", "12.50")])
def test_a_semicolon_behind_unit_is_a_misprinted_colon(line, amount):
    plan = _plan([[line]])
    assert [str(row["amount"]) for row in plan["rows"]] == [amount] * 6 and not _asked_units(plan)


@pytest.mark.parametrize("line, asks", [
    ("合计：75.00万元", True), ("合计 6 笔 75.00 万元", True), ("收入合计 75 千元", True), ("期末余额：175.00万元", True),
    ("合计：75.00元", False), ("合计：0.0075万元", False), ("合计：75.00", False), ("授信额度：75.00万元", False)])
def test_a_total_in_another_unit_that_is_the_plain_sum_asks_once(line, asks):
    """Payments that add up to 75.00 beside 合计：75.00万元 are written in 万元 too, though no line says so."""
    for place in ("above", "below"):
        plan = _plan(**{place: [[line]]})
        assert [str(row["amount"]) for row in plan["rows"]] == ["12.50"] * 6, line
        assert len(_asked_units(plan)) == asks, (line, place)
    said = _plan([["单位：万元"], ["合计：75.00万元"]])
    assert [str(row["amount"]) for row in said["rows"]] == ["125000.00"] * 6 and not _asked_units(said)


def test_a_total_without_a_figure_is_no_total():
    rows = [["交易时间", "金额"], ["2024-01-01 10:00:00", "75.00"]]
    assert unit_captions.total_in_another_unit([*rows, ["合计：，万元"]]) is None
    assert unit_captions.total_in_another_unit([*rows, ["合计：75.00万元"]])[:2] == (3, "万元")
