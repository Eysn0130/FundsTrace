"""A foreign currency named anywhere outside a table's columns is asked about; no payment counts in CNY by default beside it."""
from collections import Counter
import csv
import io
import zipfile

import openpyxl
import pytest

from app import table_archive, table_import
from test_second_table_under_an_unknown_heading import HEAD, OWN, ledger

ROWS, LATER = ledger(OWN), ledger(OWN, year=2025)


def read(lines, *, name="流水.csv", sheet=None):
    """The currencies of the payments counted; "" is asked about."""
    width = max(map(len, lines))
    lines = [[*line, *[""] * (width - len(line))] for line in lines]
    if sheet is None:
        raw = "\n".join(map(",".join, lines)).encode()
    else:
        book, held = openpyxl.Workbook(), io.BytesIO()
        book.active.title = sheet
        for line in lines:
            book.active.append(line)
        book.save(held)
        raw, name = held.getvalue(), name.replace(".csv", ".xlsx")
    plan = table_import.parse(io.BytesIO(raw), suffix=name[name.rindex("."):], _structure_reading=True, _amount_sign=True, _source_name=name)
    return dict(Counter(row["currency"] for row in plan["rows"])), plan


ASKED, YUAN = {"": 8}, {"CNY": 8}


@pytest.mark.parametrize("again", [False, True])
@pytest.mark.parametrize("title", [[], [["客户账户信息"]]])
@pytest.mark.parametrize("code", ["HKD", "usd", "港币", "美元", "840"])
@pytest.mark.parametrize("head", [["账户", "币种", "余额"], ["账号", "币种"], ["", "账户", "币种", "余额"]])
def test_a_small_table_between_the_payments(head, code, title, again):
    values = [{"币种": code, "余额": "1000.00", "": ""}.get(name, OWN) for name in head]
    found, _plan = read([HEAD, *ROWS, *title, head, values, *([HEAD] if again else []), *LATER])
    assert set(found) == {""}


def test_a_small_table_in_yuan_asks_nothing():
    assert set(read([HEAD, *ROWS, ["账户", "币种", "余额"], [OWN, "人民币", "1000.00"], HEAD, *LATER])[0]) == {"CNY"}


@pytest.mark.parametrize("title, expected", [
    *((text, ASKED) for text in ("usd", "Usd", "hkd", "HKD-港币", "USD_美元", "虚构银行usd对账单", "usd account", "币种:hkd", "外币账户")),
    *((text, YUAN) for text in ("参考汇率：USD 7.10  HKD 0.91", "非外币", "非外币账户", "840", "all", "客户:Husdon", "人民币"))])
def test_a_title_above(title, expected):
    assert read([[title], HEAD, *ROWS])[0] == expected


@pytest.mark.parametrize("cell", ["账户币种：港币", "币种：HKD", "港币", "usd"])
def test_a_cell_beside_the_table_speaks_as_a_line_above(cell):
    first = [[*ROWS[0], "", cell], *ROWS[1:]]
    assert read([HEAD, *first])[0] == ASKED
    assert "CNY" not in read([[*HEAD, "", cell], *ROWS])[0]


@pytest.mark.parametrize("cell, code", [("港币", "HKD"), ("HKD", "HKD"), ("usd", "USD"), ("美元", "USD")])
def test_a_currency_behind_every_payment_is_its_own(cell, code):
    assert read([HEAD, *([*row, "", cell] for row in ROWS)])[0] == {code: 8}
    mixed = [[*row, "", cell if number % 2 else "人民币"] for number, row in enumerate(ROWS)]
    assert read([HEAD, *mixed])[0] == {code: 4, "CNY": 4}
    # One row without it: which currency that one has is not told.
    assert "CNY" not in read([HEAD, *([*row, "", cell if number else ""] for number, row in enumerate(ROWS))])[0]


@pytest.mark.parametrize("remark", ["购汇美元", "美元货款", "美元贸易公司", "HKD 汇率 0.91"])
def test_words_beside_the_table_that_are_no_currency_ask_nothing(remark):
    assert read([HEAD, [*ROWS[0], "", remark], *ROWS[1:]])[0] == YUAN


@pytest.mark.parametrize("name, expected", [
    *((text, ASKED) for text in ("港币", "HKD", "美元活期", "港币账户流水", "usd流水", "HKD-1234", "外币", "jpy2024")),
    *((text, YUAN) for text in ("人民币", "Sheet1", "张港币", "ALL", "TOP", "流水2024"))])
def test_the_name_of_a_sheet_or_file_only_asks(name, expected):
    assert read([HEAD, *ROWS], name=name + ".csv")[0] == read([HEAD, *ROWS], sheet=name)[0] == expected


def amount_headed(name):
    return [name if text == "交易金额" else text for text in HEAD]


def test_a_name_asks_nothing_where_the_table_names_the_yuan():
    assert read([["币种：人民币"], HEAD, *ROWS], name="港币.csv")[0] == YUAN
    assert read([HEAD, *ROWS], name="外币.csv", sheet="人民币")[0] == YUAN
    assert read([amount_headed("交易金额(人民币)"), *ROWS], name="港币.csv")[0] == YUAN
    assert read([[*HEAD, "币种"], *([*row, "CNY"] for row in ROWS)], name="港币.csv")[0] == YUAN


@pytest.mark.parametrize("lines", [
    [["单位：元"], HEAD, *ROWS], [amount_headed("交易金额(元)"), *ROWS],  # 元 stands for 港元 and 美元 too.
    [[*HEAD, "手续费(元)"], *([*row, "0.00"] for row in ROWS)], [[*HEAD, "本币金额"], *([*row, "0.00"] for row in ROWS)],
    [["户名：人民币贸易行"], HEAD, *ROWS], [HEAD, *ROWS, ["参考汇率：1港币=0.91人民币"]], [HEAD, *ROWS, ["折合人民币 1200.00"]]])
def test_what_does_not_name_the_currency_of_the_payments_answers_no_name(lines):
    assert read(lines, name="港币.csv")[0] == ASKED


@pytest.mark.parametrize("empty", ["", "-"])
def test_a_currency_column_that_writes_nothing_names_none(empty):
    lines = [[*HEAD, "币种"], *([*row, empty] for row in ROWS)]
    assert "CNY" not in read(lines, name="港币.csv")[0] and "CNY" not in read(lines, sheet="美元")[0]
    assert "CNY" not in read([*lines, ["账户", "币种", "余额"], [OWN, "HKD", "1000.00"]])[0]
    assert read(lines)[0] == YUAN


@pytest.mark.parametrize("name", ["王美元流水", "张美元账户", "欧元明流水", "深圳美元国际贸易有限公司流水", "港币兑换店流水", "香港元朗流水", "李美元 流水", "购美元明细", "美元贸易公司流水",
                                  "cad", "cad导出流水", "mop_01", "rub", "CAD图纸", "客户CAD0012"])
def test_a_person_a_company_or_a_word_in_a_name_is_no_currency(name):
    assert read([HEAD, *ROWS], name=name + ".csv")[0] == read([HEAD, *ROWS], sheet=name)[0] == YUAN


@pytest.mark.parametrize("name", ["张三_港币", "招商银行港币", "离岸美金", "对公外币", "6222000HKD", "20240101usd", "HK$", "美圓", "人民币_港币", "张三hkd"])
def test_other_names_that_say_a_foreign_currency(name):
    assert read([HEAD, *ROWS], name=name + ".csv")[0] == ASKED


@pytest.mark.parametrize("package, member, expected", [
    ("包.zip", "港币/流水.csv", {"": 8}), ("港币.zip", "流水.csv", {"": 8}), ("港币.zip", "人民币/流水.csv", {"CNY": 8}), ("包.zip", "港币/人民币.csv", {"CNY": 8}), ("包.zip", "流水.csv", {"CNY": 8})])
def test_the_name_of_a_folder_or_a_package(package, member, expected):
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w") as bundle:
        bundle.writestr(member, "\n".join(map(",".join, [HEAD, *ROWS])))
    plan = table_archive.parse(io.BytesIO(held.getvalue()), structure_reading=True, source_name=package)
    assert dict(Counter(row["currency"] for row in plan["rows"])) == expected


@pytest.mark.parametrize("heading, cell", [("列9", "HKD"), ("子账户", "港币"), ("产品名称", "美元活期"), ("科目", "美元存款")])
def test_a_column_the_import_does_not_use_that_names_one_in_every_payment(heading, cell):
    assert read([[*HEAD, heading], *([*row, cell] for row in ROWS)])[0] == ASKED
    assert read([[*HEAD, heading], *([*row, cell if number % 2 else "其他"] for number, row in enumerate(ROWS))])[0] == YUAN
    assert read([[*HEAD, "手续费币种"], *([*row, "美元"] for row in ROWS)])[0] != {"USD": 8}


@pytest.mark.parametrize("title", ["美圆", "美圓", "美圓賬戶", "现汇户", "钞户", "外汇账户", "美元 (840)", "账号 6200990000000000001HKD"])
def test_more_titles_that_say_a_foreign_currency(title):
    assert read([[title], HEAD, *ROWS])[0] == ASKED


@pytest.mark.parametrize("line", [["参考汇率 USD 7.10 HKD 0.91"], ["参考汇率", "USD", "7.10"], ["美元=7.10"], ["美元账户余额：0.00"], ["港币合计 0.00"], ["外币合计：0.00"],
                                  ["可用额度(美元)：0.00"], ["深圳美元国际贸易有限公司流水"], ["张美元账户交易明细"], ["香港元朗流水"], ["收款币种 USD"], ["网点 HKD"], ["制表：cad"], ["打印人：mop"],
                                  ["联系人：cad"], ["经办 thb"], ["客户 usd"]])
def test_a_line_that_says_something_else_contradicts_no_column(line):
    assert read([line, [*HEAD, "币种"], *([*row, "CNY"] for row in ROWS)])[0] == YUAN


def test_each_part_of_a_sheet_has_its_own_title():
    head = [*HEAD, "币种"]
    def part(title, code, rows):
        return [[title], head, *([*row, code] for row in rows)]
    assert read([*part("港币账户流水", "HKD", ROWS), *part("人民币账户流水", "CNY", LATER)])[0] == {"HKD": 8, "CNY": 8}
    assert read([*part("人民币账户流水", "CNY", ROWS), *part("港币账户流水", "CNY", LATER)])[0] == {"CNY": 8}
    assert read([["港币"], head, *([*row, "CNY" if number % 2 else "HKD"] for number, row in enumerate(ROWS))])[0] == {"HKD": 4, "CNY": 4}


def test_one_word_among_remarks_speaks_for_nobody():
    assert read([HEAD, *([*row, "美元" if number == 2 else "转账"] for number, row in enumerate(ROWS))])[0] == YUAN


@pytest.mark.parametrize("heads, cells", [(["美元"], [""]), (["人民币", "美元"], ["1.00", ""]), (["美元", "港币"], ["-", "-"])])
def test_empty_columns_named_by_currencies_ask_nothing(heads, cells):
    assert read([[*HEAD, *heads], *([*row, *cells] for row in ROWS)])[0] == YUAN


@pytest.mark.parametrize("above, cells", [([["币种：美元"]], ["HKD"]), ([["币种：人民币"]], ["HKD"]), ([], ["CNY", "HKD"]), ([], ["HKD", "USD"])])
def test_an_unheaded_currency_that_something_contradicts_settles_nothing(above, cells):
    found = read([*above, HEAD, *([*row, *cells] for row in ROWS)])[0]
    assert set(found) <= {""}


@pytest.mark.parametrize("title", ["港币", "HKD", "外币", "美元账户交易明细"])
def test_a_title_against_the_column(title):
    def told(value):
        found, plan = read([[title], [*HEAD, "币种"], *([*row, value] for row in ROWS)])
        return found, plan["stats"]["reason_counts"].get("invalid_currency", 0)
    assert told("CNY") == told("人民币") == ({}, 8)
    assert told("HKD") == (({}, 8) if "美元" in title else ({"HKD": 8}, 0))


@pytest.mark.parametrize("title", ["人民币", "本外币账户", "人民币/美元账户"])
def test_a_title_that_names_the_yuan_too_contradicts_nothing(title):
    assert read([[title], [*HEAD, "币种"], *([*row, "CNY"] for row in ROWS)])[0] == YUAN


@pytest.mark.parametrize("extra", ["", "12.50"])
def test_a_column_named_by_a_currency_beside_the_currency_column_says_nothing(extra):
    """A register heads one of its many columns 美元 and writes each payment's currency in the column 币种."""
    assert read([[*HEAD, "币种", "美元"], *([*row, "人民币", extra] for row in ROWS)])[0] == YUAN


def test_a_column_of_sums_named_by_a_currency_says_nothing_of_the_payments():
    assert read([[*HEAD, "美元"], *([*row, "12.50"] for row in ROWS)])[0] == YUAN


@pytest.mark.parametrize("title", ["虚构银行账户交易明细（HKD-港币）", "明细(USD_美元)", "账户交易明细【港币/HKD】"])
def test_a_currency_and_its_code_in_brackets_of_a_title(title):
    assert read([[title], HEAD, *ROWS])[0] == ASKED


@pytest.mark.parametrize("cell", ["HKD", "港币"])
@pytest.mark.parametrize("above, same", [
    *((line, False) for line in (["账户币种：美元"], ["账户币种", "美元"], ["美元"], ["虚构银行美元账户交易明细"], [""] * 8 + ["账户币种：美元"])),
    *((line, True) for line in (["外币"], ["外币账户"], ["账户币种：外币"], ["港币"], ["账户币种：HKD"], ["美元/港币"]))])
def test_another_currency_above_contradicts_the_column(above, same, cell):
    found, plan = read([above, [*HEAD, "币种"], *([*row, cell] for row in ROWS)])
    assert found == ({"HKD": 8} if same else {}) and plan["stats"]["unresolved"] == (0 if same else 8)


@pytest.mark.parametrize("path, expected", [("港币/流水.csv", ""), ("外层/港币/流水.csv", ""), ("港币/人民币.csv", "CNY"), ("流水/一月.csv", "CNY"), ("港币.csv", "")])
@pytest.mark.parametrize("way", ["folder", "package", "named package"])
def test_the_name_of_a_folder_through_the_import(client, database, make_case, path, expected, way):
    raw = "\n".join(map(",".join, [HEAD, *ROWS])).encode()
    cid = make_case("Synthetic folder")
    if way == "folder":
        response = client.post(f"/api/v1/cases/{cid}/imports/directory/preview", files=[("files", (path, raw, "text/csv"))])
    else:
        held = io.BytesIO()
        with zipfile.ZipFile(held, "w") as bundle:
            bundle.writestr(path, raw)
        response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("港币.zip" if way == "named package" else "包.zip", held.getvalue())})
    assert response.status_code == 200, response.text
    expected = "" if way == "named package" and path == "流水/一月.csv" else expected
    assert {row["currency"] for row in response.json()["preview"]} == {expected}


@pytest.mark.parametrize("again", [False, True])
@pytest.mark.parametrize("line, asks", [(["合计USD", "", "100.00"], True), (["本页小计", "", "100.00", "美元"], True), (["合计", "", "100.00", "", "", "", "", "HKD"], True),
                                        (["合计USD", "", "0.00"], False), (["人民币合计：1200.00 美元合计：35.00"], True), (["人民币合计：1200.00 美元合计：0.00"], False), (["合计", "", "100.00"], False)])
def test_a_sum_in_a_foreign_currency_over_a_blank_column_asks(line, asks, again):
    head = [*HEAD, "币种"]
    lines = [head, *([*row, ""] for row in ROWS), line, *([head] if again else []), *([*row, ""] for row in LATER)]
    assert ("CNY" in read(lines)[0]) != asks


@pytest.mark.parametrize("head", ["交易时间,本方账号,对方账号,收付标志,交易金额,余额", "交易时间,本方账号,对方账号,收付标志,交易金额"])
@pytest.mark.parametrize("column", [None, "", "CNY"])
@pytest.mark.parametrize("line,counted", [
    ("K", 2), *((unit, 0) for unit in ("万美元", "美元（K）", "USD'000", "USD’000", "'000", "千元", "百万", "（万美元）", "US$'000", "in thousands")),
    ("美元贸易万家公司", 4), ("张万元", 4), ("vip000", 4), ("M", 4)])
def test_a_line_that_names_another_unit_makes_the_rows_wait(head, column, line, counted):
    """Between payments, without a heading of its own: whether the sums are of so many, nothing says. A unit may speak
    for the whole table, so every row asks; a lone K is no more than a line not understood, and holds those below it."""
    names = head.split(",") + ([] if column is None else ["币种"])
    values = {"本方账号": OWN, "对方账号": "6222000000009001", "收付标志": "付", "币种": column}
    rows = [[{**values, "交易时间": f"2026-05-0{day} 08:01:02", "交易金额": "50.00", "余额": f"{1000 - 50 * day}.00"}[name] for name in names]
            for day in range(1, 5)]
    assert sum(read([names, *rows[:2], [line], *rows[2:]])[0].values()) == counted


def test_a_line_that_repeats_the_unit_of_the_heading_changes_nothing():
    names = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额(万元)"]
    rows = [[f"2026-05-0{day} 08:01:02", OWN, "6222000000009001", "付", "5.00"] for day in range(1, 5)]
    assert sum(read([names, *rows[:2], ["万元"], *rows[2:]])[0].values()) == 4


@pytest.mark.parametrize("line", [["本页合计：美元 8.00"], ["本页合计", "", "", "", "美元 8.00"], ["本页小计 USD 8.00"]])
def test_a_foreign_sum_of_a_page_asks_where_the_table_names_no_currency(line):
    names = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "余额"]
    rows = [[f"2026-05-0{day} 08:01:02", OWN, "6222000000009001", "付", "50.00", f"{1000 - 50 * day}.00"] for day in range(1, 5)]
    assert "CNY" not in read([names, *rows[:2], line, *rows[2:]])[0]


NAMED = ["虚构银行账户交易明细（HKD）", "虚构银行账户交易明细(HKD)", "虚构银行上海分行账户交易明细（港币）", "虚构公司交易明细（港元）", "银行交易明细（HKD）", "虚构港币屋交易明细（HKD）",
         "虚构港币屋便利店港币账户明细", "ABC Bank 交易明细（HKD）", "虚构银行2026年5月交易明细（HKD）", "虚构公司【港币】", "虚构银行交易明细（币种HKD）", "虚构银行交易明细 HKD",
         "虚构银行交易明细-HKD", "虚构银行账户交易明细HKD"]


@pytest.mark.parametrize("below", [(), (["账号：6200990000000000001"],)])
@pytest.mark.parametrize("title", NAMED)
def test_a_currency_in_the_title_counts_whatever_name_stands_before_it(title, below):
    """The tester's two cases on b50c783d: behind a bank's name the contradiction counted in silence."""
    for written, counted in (("CNY", 0), ("人民币", 0), ("USD", 0), ("HKD", 3)):
        plan = _titled([[title], *below], written)
        assert len(plan["rows"]) == counted and {row["currency"] for row in plan["rows"]} <= {"HKD"}, written


@pytest.mark.parametrize("title", ["虚构港币屋便利店交易明细", "虚构美元贸易公司交易明细", "虚构公司（美元贸易部）交易明细", "虚构公司（港币屋）交易明细", "虚构银行交易明细（活期）",
                                   "虚构银行交易明细（人民币）", "张美元账户明细"])
def test_a_currency_word_inside_a_name_is_none(title):
    assert [row["currency"] for row in _titled([[title]], "CNY")["rows"]] == ["CNY"] * 3


def _titled(above, currency):
    out = io.StringIO()
    csv.writer(out).writerows([*above, ["交易时间", "本方账号", "交易金额", "收付标志", "余额", "币种", "对方账号", "对方户名"], *(
        [f"2026-05-0{n} 08:01:02", "6200990000000000001", "12.50", "收", str(100 + 12.5 * n), currency, "6200880000000000019", "虚构甲"] for n in range(1, 4))])
    return table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")


OWN_WORDS = ["港币(1)", "港币 - 副本", "港币1", "1.港币", "港币账户1", "流水_HKD_2024Q1", "港幣月結單202403", "港幣戶口", "eStatement HKD", "HSBC HKD", "美元账户_张三", "HKD-张三",
             "美元流水（已核）", "美元资金流水", "台币", "卢布", "虚构银行(香港)有限公司 港币往来账户月结单", "港币支票户口", "美元转账记录", "美元部分", "*** 美元 ***", "仅港币", "冻结美元账户"]


@pytest.mark.parametrize("place", ["file", "sheet", "title", "title beside others"])
@pytest.mark.parametrize("name", OWN_WORDS)
def test_a_currency_that_stands_as_a_word_of_its_own_asks(name, place):
    """The review of b50c783d: one word the list did not know let 70 of 138 names through."""
    if place == "sheet" and "*" in name:
        pytest.skip("no sheet can have this name")
    if "title" in place:
        found = read([[name] if place == "title" else ["虚构资料", name], HEAD, *ROWS])[0]
    else:
        found = read([HEAD, *ROWS], **{"sheet": name} if place == "sheet" else {"name": name + ".csv"})[0]
    assert found == ASKED


NO_CURRENCY = ["虚构港币屋便利店交易明细", "虚构美元贸易公司流水", "张美元账户", "欧元明流水", "深圳美元国际贸易有限公司流水", "港币兑换店流水", "香港元朗流水", "李美元 流水", "购美元明细", "平台币流水",
               "更新元数据", "新币种说明", "每日元气茶饮", "节日元宵活动", "CAD图纸", "虚构美元债券基金流水", "不含美元账户流水", "人民币流水2024Q1", "美元存款利率以公告为准",
               "温馨提示：美元存款利率以公告为准", "虚构日元料理店流水", "美元路支行流水", "虚构银行流水(1)", "网点 HKD"]


@pytest.mark.parametrize("place", ["file", "title"])
@pytest.mark.parametrize("name", NO_CURRENCY)
def test_a_name_a_rate_or_a_note_is_no_currency(name, place):
    """Above a column that writes the yuan, too, where the older notes don't already ask."""
    column = [[*HEAD, "币种"], *([*row, "CNY"] for row in ROWS)]
    assert (read([HEAD, *ROWS], name=name + ".csv") if place == "file" else read([[name], *column]))[0] == YUAN


SUMS = ["总计：4290.22美元", "總計 HKD 4290.22", "總額：港幣 4290.22", "Sub-total HKD 4,290.22", "累计 HKD 4290.22", "汇总 USD 4290.22", "本页发生额 USD 4290.22", "本期发生额：港币 4290.22",
        "交易笔数：8 交易总额：USD4290.22", "合计 $4,290.22", "合计 CNY 4255.22 USD 35.00", "期末余额：8439.00美元", "Closing Balance USD 8,439.00", "承前页 USD 5000.00",
        "人民币合计：1200.00 美元合计：35.00"]


@pytest.mark.parametrize("where", ["end", "between"])
@pytest.mark.parametrize("column", [None, "", "元"])
@pytest.mark.parametrize("line", SUMS)
def test_every_kind_of_sum_in_a_foreign_currency_asks(line, column, where):
    more = [] if column is None else [column]
    lines = [[*HEAD, *(["币种"] if more else [])], *([*row, *more] for row in ROWS), [line], *([*row, *more] for row in (LATER if where == "between" else ()))]
    assert "CNY" not in read(lines)[0]


@pytest.mark.parametrize("line", ["人民币合计：1200.00 美元合计：0.00", "合计 USD 0.00 CNY 1200.00", "合计 1200.00 元", "总计：1200.00 汇率 USD 7.10", "合计 8 笔 虚构美元贸易公司 3 笔"])
def test_a_sum_that_holds_no_foreign_money_asks_nothing(line):
    assert read([[*HEAD, "币种"], *([*row, ""] for row in ROWS), [line]])[0] == YUAN


@pytest.mark.parametrize("place", ["file", "sheet"])
@pytest.mark.parametrize("cell", ["元", "¥", "无", "null", "N/A", "-", ""])
def test_a_currency_cell_that_names_none_doesnt_answer_the_name(cell, place):
    lines = [[*HEAD, "币种"], *([*row, cell] for row in ROWS)]
    assert read(lines, **{"sheet": "港币"} if place == "sheet" else {"name": "港币.csv"})[0] in ({}, ASKED)
    assert read(lines)[0] == YUAN  # Without such a name 元 stays the yuan.


def test_blank_cells_beside_one_that_writes_the_currency_of_the_name_ask():
    lines = [[*HEAD, "币种"], *([*row, "" if at else "HKD"] for at, row in enumerate(ROWS))]
    assert "CNY" not in read(lines, name="港币.csv")[0]
    assert read([[*HEAD, "币种"], *([*row, "" if at else "CNY"] for at, row in enumerate(ROWS))], name="港币.csv")[0] == YUAN


@pytest.mark.parametrize("heading, cells", [("子账户", ["港币", "人民币"]), ("科目", ["美元活期", "港币活期"]), ("产品名称", ["人民币活期", "美元活期"]), ("列9", ["USD", "CNY"]), ("产品名称", ["港币活期宝"]),
                                            ("产品名称", ["美元一本通"]), ("科目名称", ["外汇活期储蓄存款-美元"]), ("子账号", ["001USD"]), ("钞汇标识", ["美元钞户"])])
def test_an_unused_column_that_names_a_currency_in_every_payment(heading, cells):
    assert "CNY" not in read([[*HEAD, heading], *([*row, cells[at % len(cells)]] for at, row in enumerate(ROWS))])[0]


@pytest.mark.parametrize("heading, cells", [("产品名称", ["人民币活期"]), ("产品名称", ["本外币一本通"]), ("子账户", ["人民币", ""]), ("商品", ["虚构美元贸易公司"])])
def test_an_unused_column_that_names_none_of_the_payments(heading, cells):
    assert read([[*HEAD, heading], *([*row, cells[at % len(cells)]] for at, row in enumerate(ROWS))])[0] == YUAN


@pytest.mark.parametrize("behind", ["HKD", "-HKD", " USD", "(港币)"])
def test_the_own_account_that_names_the_currency(behind):
    at = HEAD.index(next(name for name in HEAD if name in ("账号", "本方账号")))
    assert "CNY" not in read([HEAD, *([*row[:at], row[at] + behind, *row[at + 1:]] for row in ROWS)])[0]


@pytest.mark.parametrize("heading, form, asks", [("账户余额(美元)", "{}", True), ("Balance (HKD)", "{}", True), (None, "USD {}", True), (None, "{}美元", True), (None, "US${}", True),
                                                 ("账户余额(元)", "{}", False), ("账户余额(人民币)", "{}", False)])
def test_a_balance_that_names_the_currency(heading, form, asks):
    at = next(at for at, name in enumerate(HEAD) if "余额" in name)
    lines = [[*HEAD[:at], heading or HEAD[at], *HEAD[at + 1:]], *([*row[:at], form.format(row[at]), *row[at + 1:]] for row in ROWS)]
    assert ("CNY" in read(lines)[0]) != asks


@pytest.mark.parametrize("line", ["以上为美元交易", "以上均为美元"])
def test_a_line_that_speaks_of_the_rows_above_it(line):
    assert "CNY" not in read([[*HEAD, "币种"], *([*row, ""] for row in ROWS), [line], *([*row, ""] for row in LATER)])[0]


@pytest.mark.parametrize("where", ["end", "between"])
@pytest.mark.parametrize("column", [None, "", "元"])
@pytest.mark.parametrize("line", ["支出 USD 420.82 收入 USD 3869.40", "本期借方 USD 420.82 贷方 USD 3,869.40", "结余 HKD 8439.00", "收入总金额 HKD 3869.40", "Ending bal. HKD 8439.00",
                                  "合计 USD 4,290.22 汇率 7.1", "余额 USD 8439.00", "可用余额：美元 8439.00", "共 8 笔 4290.22 美元", "总金额 4290.22 USD", "虚构乙项 USD 12.00"])
def test_any_line_without_a_time_that_has_a_foreign_currency_beside_a_figure_asks(line, column, where):
    more = [] if column is None else [column]
    lines = [[*HEAD, *(["币种"] if more else [])], *([*row, *more] for row in ROWS), [line], *([*row, *more] for row in (LATER if where == "between" else ()))]
    assert "CNY" not in read(lines)[0]


@pytest.mark.parametrize("line", ["汇率 USD 7.10", "美元汇率 7.10", "美元买入价 牌价 710.00", "折合美元 4290.22", "支出 420.82 折算 USD 60.10", "手续费 USD 5.00",
                                  "支出 USD 0.00", "虚构美元贸易公司 3 笔"])
def test_a_line_whose_foreign_figure_is_no_money_of_the_table_asks_nothing(line):
    """Over a blank column. Without one the older reading of notes asks about a list of currencies (可办理币种：人民币、美元)."""
    assert read([[*HEAD, "币种"], *([*row, ""] for row in ROWS), [line]])[0] == YUAN


@pytest.mark.parametrize("heading", ["可用余额(美元)", "美元余额", "余额 USD", "USD Balance", "账户余额（HKD）"])
@pytest.mark.parametrize("own", [True, False])
def test_every_heading_of_a_balance_that_names_a_foreign_currency_asks(heading, own):
    at = next(at for at, name in enumerate(HEAD) if "余额" in name)
    lines = [[*HEAD[:at], heading, *HEAD[at + 1:]], *ROWS] if own else [[*HEAD, heading], *([*row, row[at]] for row in ROWS)]
    assert "CNY" not in read(lines)[0]
    assert read([[*lines[0], "币种"], *([*row, "CNY"] for row in lines[1:])])[0] == YUAN


@pytest.mark.parametrize("heading", ["美元余额折人民币", "对方余额(美元)"])
def test_a_balance_in_the_yuan_or_of_another_asks_nothing(heading):
    at = next(at for at, name in enumerate(HEAD) if "余额" in name)
    assert read([[*HEAD, heading], *([*row, row[at]] for row in ROWS)])[0] == YUAN


@pytest.mark.parametrize("name", ["美元账户流水（请核对）", "美元账户（不含利息）", "港币流水（未兑换）", "港币账户2024除利息", "美元账户手续费明细", "HKD statement please check", "HKD虚构公司"])
def test_a_note_behind_the_currency_of_a_name_takes_nothing_from_it(name):
    assert read([HEAD, *ROWS], name=name + ".csv")[0] == ASKED


@pytest.mark.parametrize("name", ["USD贸易公司", "不含美元账户", "美元汇率表", "请核对"])
def test_a_note_before_the_currency_of_a_name_or_a_trade_still_does(name):
    assert read([HEAD, *ROWS], name=name + ".csv")[0] == YUAN


@pytest.mark.parametrize("heading, cell", [("子账户", "港币"), ("产品名称", "美元活期")])
def test_an_unused_column_against_the_currency_column_is_asked_once_for_the_table(heading, cell):
    """Rulings of 2026-12-29: on every payment beside 币种 人民币 as a title does; blank on one, for all rows."""
    head = [*HEAD, heading, "币种"]
    assert "CNY" not in read([head, *([*row, cell, "人民币"] for row in ROWS)])[0]
    assert "CNY" not in read([head[:-1], *([*row, "" if at == 3 else cell] for at, row in enumerate(ROWS))])[0]
    assert "CNY" not in read([head, *([*row, "" if at == 3 else cell, "人民币"] for at, row in enumerate(ROWS))])[0]
    # Every row has a currency of its own and nothing contradicts it.
    code = "HKD" if cell == "港币" else "USD"
    assert read([head, *([*row, cell, code] for row in ROWS)])[0] == {code: 8}
    assert read([head, *([*row, "人民币", "人民币"] for row in ROWS)])[0] == YUAN
    # One cell among others proves nothing of the table; other words there say nothing of a currency.
    assert read([head[:-1], *([*row, cell if at == 3 else ""] for at, row in enumerate(ROWS))])[0] == YUAN
    assert read([head[:-1], *([*row, cell if at % 2 else "虚构甲"] for at, row in enumerate(ROWS))])[0] == YUAN
