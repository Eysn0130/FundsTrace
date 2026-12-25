"""Synthetic originals only: what is listed for a numbered question whose answer could not be verified."""
from io import BytesIO
import re

import pytest
from docx import Document
from openpyxl import Workbook

from app.services.knowledge import evidence, excerpts

from knowledge_fixtures import document
from original_fixtures import overwrite

QUESTION = "合同 QH-HT-93 的价款是多少？"
HEAD = "# 设备服务合同\n\n合同编号：QH-HT-93\n甲方：林合成\n\n"
TOTAL = "本合同总价为人民币 125000.00 元。"


def listed(tmp_path, *sources, question=QUESTION):
    docs = [document(tmp_path, i, name, raw if isinstance(raw, bytes) else raw.encode())
            for i, (name, raw) in enumerate(sources, 1)]
    result = excerpts.collect(tmp_path, docs, question)
    return result and ([row["text"] for row in result["rows"]], [text for text, _ in result["notes"]])


def test_a_document_about_one_contract_lists_its_later_clause_with_the_line_it_stands_on(tmp_path):
    doc = document(tmp_path, 1, "合同.md", (HEAD + TOTAL + "\n").encode())
    result = excerpts.collect(tmp_path, [doc], QUESTION)
    assert [(row["text"], row["where"]) for row in result["rows"]] == [
        ("合同编号：QH-HT-93", "第 3 行"), (TOTAL, "第 6 行")]
    for row in result["rows"]:
        block, start, end = row["position"]
        assert doc["locations"][block]["text"][start:end] == row["text"]
    # Only the contract's own clause lacks the number, and the file is always named beside it.
    assert [row["bare"] for row in result["rows"]] == [False, True]
    assert result["notes"] == [(excerpts.PARTIAL, [doc["id"]])]


@pytest.mark.parametrize("change", ["本合同自即日起作废，由合同 QH-HT-99 取代。", "本协议已作废，见协议编号 XY-05。",
                                    "本合同不再执行。", "本合同予以废止。", "总价修改为附件所列数额。", "上述总价有误。",
                                    "价款改按八折计。", "本合同未获批准。", "甲方已拒绝签字。",
"双方签署解除协议，本合同自始不发生效力。", "经协商价格下调百分之二十。",
                                    "以双方最终结算金额为准。", "该合同已作废。"])
def test_a_later_sentence_that_withdraws_or_changes_the_contract_is_always_listed(tmp_path, change):
    rows, _ = listed(tmp_path, ("合同.md", HEAD + TOTAL + "\n" + change + "\n"))
    assert change in rows


def test_a_draft_title_is_listed_with_the_amount(tmp_path):
    title = "# 设备服务合同（草稿，未签署）"
    rows, _ = listed(tmp_path, ("合同.md", title + "\n\n合同编号：QH-HT-93\n\n" + TOTAL + "\n"))
    assert rows[0] == title and TOTAL in rows


@pytest.mark.parametrize("other", ["附：补充采购合同\n总价 38000.00 元。", "另一份合同总价 38000.00 元。",
                                   "合同编号：QH-HT-94\n本合同总价为人民币 38000.00 元。"])
def test_an_unnumbered_amount_is_not_listed_beside_a_second_agreement(tmp_path, other):
    rows, notes = listed(tmp_path, ("合同.md", HEAD + TOTAL + "\n\n" + other + "\n"))
    assert not any("38000" in row or "125000" in row for row in rows)
    assert excerpts.UNNUMBERED in notes


def test_every_document_writing_the_number_is_listed_and_no_other_record(tmp_path):
    rows, notes = listed(tmp_path, ("甲.md", "合同 QH-HT-93 价款为人民币 1.00 元。\n"),
                         ("乙.md", "合同 QH-HT-93 价款为人民币 2.00 元。\n"),
                         ("丙.md", "合同 QH-HT-95 价款为人民币 3.00 元。\n"))
    assert rows == ["合同 QH-HT-93 价款为人民币 1.00 元。", "合同 QH-HT-93 价款为人民币 2.00 元。"] and not notes


def test_the_registration_rule_keeps_the_amount_line_of_its_number(tmp_path):
    amount = "本次退款申请登记的金额为人民币 3200.00 元。"
    rows, _ = listed(tmp_path, ("登记.txt", "登记编号 QH-RX-801，原订单为 QH-0101。\n" + amount + "\n"
                                "登记编号 QH-RX-802，原订单为 QH-0102。\n本次退款申请登记的金额为人民币 9.00 元。\n"),
                     question="QH-RX-801 的申请金额？")
    assert rows == ["登记编号 QH-RX-801，原订单为 QH-0101。", amount]


@pytest.mark.parametrize(("table", "row"), [
    ("| 合同编号 | 总价（元） |\n|---|---|\n| QH-HT-93 | 800.00 |\n| 合计 | 1700.00 |\n", "合同编号：QH-HT-93，总价（元）：800.00"),
    ("| 合同编号 | 总价 |\n|---|---|\n| QH-HT-93 | 800.00 |\n", None),
    ("（单位：万元）\n\n| 合同编号 | 总价 |\n|---|---|\n| QH-HT-93 | 800.00 |\n", None),
    ("| 合同编号 | 金额（元） | 金额（元） |\n|---|---|---|\n| QH-HT-93 | 800.00 | 300.00 |\n", None),
    ("| 合同编号 | 金额（元） | 备注 |\n|---|---|---|\n| | 申请 | 批准 |\n| QH-HT-93 | 800.00 | 300.00 |\n", None)])
def test_a_table_row_is_listed_only_under_columns_that_name_themselves_and_their_unit(tmp_path, table, row):
    assert listed(tmp_path, ("台账.md", table)) == (([row], [excerpts.PARTIAL]) if row else ([], [excerpts.ELSEWHERE]))


def test_csv_xlsx_and_docx_tables_read_their_own_header(tmp_path):
    cells = [["合同编号", "总价（元）"], ["QH-HT-93", "800.00"], ["QH-HT-94", "900.00"]]
    book, page = Workbook(), Document()
    for row in cells:
        book.active.append(row)
    table = page.add_table(rows=0, cols=2)
    for row in cells:
        for cell, value in zip(table.add_row().cells, row):
            cell.text = value
    files = {"表.csv": "\n".join(",".join(row) for row in cells).encode()}
    for name, item in (("表.xlsx", book), ("表.docx", page)):
        buffer = BytesIO()
        item.save(buffer)
        files[name] = buffer.getvalue()
    for name, raw in files.items():
        assert listed(tmp_path, (name, raw)) == (["合同编号：QH-HT-93，总价（元）：800.00"], [excerpts.PARTIAL]), name


def test_page_breaks_never_join_or_shorten_a_figure():
    def rows(*pages):
        return excerpts.units("合同.pdf", [{"where": f"第 {i} 页", "text": text} for i, text in enumerate(pages, 1)])
    row, = rows("合同 QH-HT-93 价款为人民币\n125000.00 元。")
    assert row.text == "合同 QH-HT-93 价款为人民币 125000.00 元。" and row.readable
    row, = rows("该合同已作\n废。")
    assert row.text == "该合同已作废。"
    assert not rows("价款 1\n25000.00 元。")[0].readable
    assert [row.readable for row in rows("首页完。合同 QH-HT-93 价款 12", "5000.00 元。次句完。")] == [True, False, False, True]
    assert not any(row.readable for row in rows("价款为人民币 12 保密资料。", "5000.00 元。"))
    assert not rows("合同编号 总价（万元） 已付（万元）\nQH-HT-93 800.00 300.00")[0].readable


def test_too_many_sentences_name_the_file_instead_of_a_partial_list(tmp_path):
    many = "合同 QH-HT-93 价款为人民币 1.00 元。\n" * (excerpts.MAX_ROWS + 1)
    assert listed(tmp_path, ("合同.md", many)) == ([], [excerpts.MANY])


@pytest.mark.parametrize("question", ["设备合同的价款是多少？", "合同 QH-ZZ-99 的价款是多少？"])
def test_without_a_number_found_in_the_originals_the_plain_notice_stays(tmp_path, question):
    assert listed(tmp_path, ("合同.md", HEAD + TOTAL), question=question) is None


def test_one_number_naming_two_kinds_of_record_is_not_listed(tmp_path):
    assert listed(tmp_path, ("甲.md", "合同编号：QH-93\n价款为 1.00 元。\n"), ("乙.md", "登记编号：QH-93\n"),
                  question="QH-93 多少钱？") is None


def test_a_recognized_scan_is_named_but_never_quoted(tmp_path):
    doc = document(tmp_path, 1, "合同.md", (HEAD + TOTAL).encode())
    result = excerpts.collect(tmp_path, [{**doc, "scans": {"1": "合成"}}], QUESTION)
    assert result == {"rows": [], "notes": [(excerpts.SCANNED, [doc["id"]])]}


def test_a_retrieved_scan_is_named_beside_the_text_originals_even_when_it_misread_the_number(tmp_path):
    docs = [document(tmp_path, i, name, text.encode()) for i, (name, text) in enumerate(
        [("合同.md", "合同 QH-HT-93 价款为 1.00 元。"), ("扫描.md", "合同 QH-HT-98 价款为 9.00 元。")], 1)]
    docs[1]["scans"] = {"1": "合成"}
    result = excerpts.collect(tmp_path, docs, QUESTION, [doc["id"] for doc in docs])
    assert [row["text"] for row in result["rows"]] == ["合同 QH-HT-93 价款为 1.00 元。"]
    assert result["notes"] == [(excerpts.SCANNED, [docs[1]["id"]])]


def test_one_missing_number_of_two_keeps_the_plain_notice(tmp_path):
    assert listed(tmp_path, ("合同.md", HEAD + TOTAL), question="合同 QH-HT-93 和合同 QH-ZZ-99 各多少钱？") is None


def test_a_changed_original_is_not_quoted(tmp_path):
    doc = document(tmp_path, 1, "合同.md", (HEAD + TOTAL).encode())
    overwrite(tmp_path / "originals" / doc["sha256"], b"changed")
    assert excerpts.collect(tmp_path, [doc], QUESTION) is None


def test_same_named_files_stay_distinct_in_the_links(tmp_path):
    docs = [document(tmp_path, i, "合同.md", f"合同 QH-HT-93 价款为人民币 {i}.00 元。".encode()) for i in (1, 2)]
    links = evidence.excerpt_links(docs, {"lead": excerpts.LEAD, **excerpts.collect(tmp_path, docs, QUESTION)})
    assert [(row["ordinal"], row["name"]) for row in links["rows"]] == [
        (0, "合同.md · 第 1 份 · 第 1 行"), (1, "合同.md · 第 2 份 · 第 1 行")]


@pytest.mark.parametrize(("text", "row"), [
    ("合同 QH-HT-93 价款为人民币 1000.00 元；该数不含税，且仅为预估。\n", "合同 QH-HT-93 价款为人民币 1000.00 元；该数不含税，且仅为预估。"),
    ("合同 QH-HT-93 价款为人民币 1000.00 元，但该价款\n仅为上限，实际按结算付款。\n", "合同 QH-HT-93 价款为人民币 1000.00 元，但该价款 / 仅为上限，实际按结算付款。"),
    ("合同编号：QH-HT-93\n本合同更新前的不含税\n总价为人民币 125000.00 元。\n", "本合同更新前的不含税 / 总价为人民币 125000.00 元。")])
def test_a_sentence_keeps_what_limits_its_amount(tmp_path, text, row):
    rows, _ = listed(tmp_path, ("合同.txt", text))
    assert row in rows and sum("元" in item for item in rows) == 1


@pytest.mark.parametrize("other", ["流水号：QH-LS-71\n支付金额为人民币 1500.00 元。", "订单编号：DD-0071\n违约金为人民币 1500.00 元。",
                                   "附件二 备件报价\n备件费 1500.00 元。"])
def test_an_unnumbered_amount_below_another_number_or_an_attachment_is_not_listed(tmp_path, other):
    rows, notes = listed(tmp_path, ("合同.md", HEAD + TOTAL + "\n\n" + other + "\n"))
    assert TOTAL in rows and not any("1500" in row for row in rows) and excerpts.UNNUMBERED in notes


@pytest.mark.parametrize(("name", "raw"), [
    ("表.csv", '合同编号,总价（元）,备注\nQH-HT-93,"1,250.00"\n'), ("表.csv", '合同编号,总价（元）\nQH-HT-93,"1,250.00\n'),
    ("表.csv", "合同编号;总价（元）\nQH-HT-93;1250.00\n"),
    ("表.md", "| 合同编号 | 名称 | 总价（元） | 已付（元） |\n|---|---|---|---|\n| QH-HT-93 | 甲\\|乙 | 800.00 |\n"),
    ("表.md", "| 合同编号 | 期次 | 应付（元） |\n|---|---|---|\n| QH-HT-93 | 第一期 | 4.00 |\n|  | 第二期 | 6.00 |\n"),
    ("表.md", "| 合同编号 | 总价（元） |\n|---|---|\n| QH-HT-93 | 8.00 |\n| 注：以上各项已作废 | |\n"),
    ("表.md", "单位：万元\n\n| 合同编号 | 总价（元） |\n|---|---|\n| QH-HT-93 | 8.00 |\n"),
    ("表.md", "| 合同编号 | 标的额 |\n|---|---|\n| QH-HT-93 | 800 |\n")])
def test_a_table_that_cannot_be_read_for_certain_names_the_file_only(tmp_path, name, raw):
    assert listed(tmp_path, (name, raw)) == ([], [excerpts.ELSEWHERE])


@pytest.mark.parametrize("rows", [
    [["单位：万元"], ["编制：林合成"], ["合同编号", "总价"], ["QH-HT-93", "800.00"]],
    [["合同编号", "总价（元）"], ["QH-HT-93", "800.00"], [], ["合同编号", "已付（元）"], ["QH-HT-93", "300.00"]],
    [["合同编号", "期次", "应付（元）"], ["QH-HT-93", "第一期", "4.00"], [None, "第二期", "6.00"]],
    [["合同编号", "总价（元）"], ["QH-HT-93", "800.00"], ["注：以上各项已作废"]]])
def test_a_worksheet_that_cannot_be_read_for_certain_names_the_file_only(tmp_path, rows):
    book, buffer = Workbook(), BytesIO()
    for row in rows:
        book.active.append(row)
    book.save(buffer)
    assert listed(tmp_path, ("表.xlsx", buffer.getvalue())) == ([], [excerpts.ELSEWHERE])


def test_a_leading_empty_cell_does_not_shift_the_columns(tmp_path):
    table = "| 序号 | 合同编号 | 总价（元） | 已付（元） |\n|---|---|---|---|\n|| QH-HT-93 | 800.00 | 300.00 |\n"
    assert listed(tmp_path, ("表.md", table)) == (["合同编号：QH-HT-93，总价（元）：800.00，已付（元）：300.00"], [excerpts.PARTIAL])


@pytest.mark.parametrize("other", [("补充.md", "补充协议编号：QH-HT-93-1\n价款改为人民币 98000.00 元。\n"),
                                   ("乙.md", "合同 QH－HT－93 价款为人民币 90000.00 元。\n"), ("QH-HT-93.md", "总价另计。\n")])
def test_a_file_with_a_near_number_or_only_a_named_one_is_pointed_to(tmp_path, other):
    rows, notes = listed(tmp_path, ("合同.md", "合同 QH-HT-93 价款为人民币 1.00 元。\n"), other)
    assert rows == ["合同 QH-HT-93 价款为人民币 1.00 元。"] and excerpts.RELATED in notes


def test_a_named_file_still_points_to_another_file_with_the_same_number(tmp_path):
    rows, notes = listed(tmp_path, ("甲.md", "合同 QH-HT-93 价款为人民币 1.00 元。\n"),
                         ("乙.md", "合同 QH-HT-93 价款为人民币 2.00 元。\n"), question="《甲.md》中合同 QH-HT-93 的价款？")
    assert rows == ["合同 QH-HT-93 价款为人民币 1.00 元。"] and excerpts.RELATED in notes


CONTRACT = """设备采购合同

合同编号：QH-HT-93
签订日期：2026 年 3 月 5 日

甲方（买方）：林合成
乙方（卖方）：青禾测试设备有限公司

根据《民法典》及相关规定，双方经协商一致，订立本合同。

第一条 标的
乙方向甲方供应测试设备三台，规格见附件一。

第二条 价款与支付
1. 本合同总价为人民币 125000.00 元（含税）。
2. 合同签订后五日内，甲方支付首付款人民币 25000.00 元。
3. 设备验收合格后，甲方支付剩余价款人民币 100000.00 元。

第三条 交付
乙方应于 2026 年 4 月 30 日前交付。逾期交付的，每日按合同总价的千分之一支付违约金。

第四条 合同变更与解除
任何一方变更本合同，应书面通知对方。未尽事宜，双方可另行签订补充协议。

第五条 争议解决
因本合同产生的争议，由甲方所在地法院管辖。本合同一式两份，双方各执一份。
"""


def test_an_ordinary_contract_lists_its_amounts_through_its_own_wording(tmp_path):
    rows, notes = listed(tmp_path, ("采购合同.txt", CONTRACT))
    assert rows[:5] == ["合同编号：QH-HT-93", "第二条 价款与支付", "1. 本合同总价为人民币 125000.00 元（含税）。",
                        "2. 合同签订后五日内，甲方支付首付款人民币 25000.00 元。",
                        "3. 设备验收合格后，甲方支付剩余价款人民币 100000.00 元。"]
    assert notes == [excerpts.PARTIAL]


@pytest.mark.parametrize("other", ["备件采购合同\n总价为人民币 7.00 元。", "丙公司的采购合同总价为人民币 7.00 元。",
                                   "另一份协议总价为人民币 7.00 元。"])
def test_a_second_agreement_in_an_ordinary_contract_withholds_every_unnumbered_amount(tmp_path, other):
    rows, notes = listed(tmp_path, ("采购合同.txt", CONTRACT + "\n" + other + "\n"))
    assert not any(re.search(r"\d\.00", row) for row in rows) and excerpts.UNNUMBERED in notes


OTHERS = ["甲方与丙公司签订合同一份。", "甲方与丙公司订立合同如下：", "丙公司正在履行合同。", "双方另行签订备件采购合同。",
          "甲方可签订备件采购合同。", "双方已另行签署补充协议。", "未尽事宜见备件采购合同。", "合同二：备件采购。",
          "协议书（二〇二六）丙字五号", "合同名称：备件采购", "备件采购单", "备件采购意向书", "第二部分 备件", "## 备件",
          "补充条款", "供货方：丙公司"]


@pytest.mark.parametrize("other", OTHERS)
def test_two_different_totals_are_never_listed_side_by_side(tmp_path, other):
    source = "合同编号：QH-HT-93\n" + TOTAL + "\n" + other + "\n总价为人民币 38000.00 元。\n"
    rows, notes = listed(tmp_path, ("合同.md", source))
    assert not any("125000" in row or "38000" in row for row in rows) and excerpts.UNNUMBERED in notes


@pytest.mark.parametrize("other", OTHERS[:10])
def test_another_agreement_withholds_an_unnumbered_amount_that_is_no_total(tmp_path, other):
    source = "合同编号：QH-HT-93\n" + TOTAL + "\n" + other + "\n违约金为人民币 38000.00 元。\n"
    rows, notes = listed(tmp_path, ("合同.md", source))
    assert not any("38000" in row for row in rows) and excerpts.UNNUMBERED in notes


@pytest.mark.parametrize("line", ["丙公司已付 500.00 元", "合同 QH-HT-94 已付 200.00 元"])
def test_records_on_their_own_lines_are_not_run_together(tmp_path, line):
    rows, _ = listed(tmp_path, ("台账.txt", line + "\n合同 QH-HT-93 尚未付款\n合同 QH-HT-95 未付款\n"))
    assert rows == ["合同 QH-HT-93 尚未付款"]


@pytest.mark.parametrize("other", [*OTHERS[:10], "附：补充采购合同", "另一份合同如下：", "备件采购合同", "丙公司的采购合同情况如下："])
@pytest.mark.parametrize("own", ["本合同价款见附件。", "本合同总价为人民币壹拾贰万伍仟元整。"])
def test_another_agreement_counts_before_the_first_figure_too(tmp_path, own, other):
    rows, notes = listed(tmp_path, ("合同.md", "合同编号：QH-HT-93\n" + own + "\n\n" + other + "\n\n总价为人民币 38000.00 元。\n"))
    assert not any("38000" in row for row in rows) and excerpts.UNNUMBERED in notes


def test_the_documents_own_title_below_its_number_is_not_another_agreement(tmp_path):
    rows, _ = listed(tmp_path, ("合同.md", "合同编号：QH-HT-93\n签订地点：青禾\n\n设备采购合同\n\n" + TOTAL + "\n"))
    assert TOTAL in rows


@pytest.mark.parametrize(("first", "second", "same"), [
    ("100000 元", "10000 元", False), ("125000 元", "125,000.00 元", True), ("12.5 万元", "125000 元", True),
    ("壹拾贰万伍仟元整", "125000.00 元", True), ("壹拾贰万伍仟元整", "38000.00 元", False)])
def test_totals_compare_as_amounts(tmp_path, first, second, same):
    lines = [f"本合同总价为人民币 {first}。", f"总价 {second}含运费。"]
    rows, _ = listed(tmp_path, ("合同.md", "合同编号：QH-HT-93\n" + "\n".join(lines) + "\n"))
    assert rows[1:] == (lines if same else [])


def test_a_share_of_the_total_is_not_a_second_total(tmp_path):
    share = "验收后付至合同总价 30%，质保期满付清。"
    rows, _ = listed(tmp_path, ("合同.md", "合同编号：QH-HT-93\n" + TOTAL + "\n" + share + "\n"))
    assert TOTAL in rows
