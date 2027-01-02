"""A page with the right amount is published although the original holds other amounts. A wrong one is not."""
import pytest

from app.services.knowledge import review
from knowledge_fixtures import document
from test_knowledge_reference_scope import summary

RECORD = """询问笔录
编号：BL-A-008
问：丁测试是否退回过款项？
答：退过一次，金额是 36,000.00 元，日期为 2026-03-12。
问：戊测试退给林合成多少钱？
答：戊测试说退了 600.00 元。"""
PROJECT = "项目概况\n项目代号：QH-A-739\n项目预算：560,000.00 元\n\n进度\n第一阶段已完成，第二阶段进行中"
CONTRACT = """借款合同
合同编号：HT-A-001
出借人（甲方）：林合成　　借款人（乙方）：周测试
甲方向乙方出借人民币 120,000.00 元（大写：壹拾贰万元整）。
逾期还款的，每逾期一日支付违约金 500.00 元。"""
RECEIPT = "收据编号：SJ-A-017\n今收到林合成交来借款人民币 120,000.00 元。\n收款人：周测试\n日期：2026-03-02"
TWO = "合同编号：HT-A-001\n借款金额：120,000.00 元\n\n合同编号：HT-A-002\n借款金额：80,000.00 元"


def shown(folder, source, title, text):
    view = summary([document(folder, 1, "原件.txt", source.encode())], text)
    view["pages"][0]["title"] = title
    page, = review.project(view, folder, workspace=True)["pages"]
    return page


@pytest.mark.parametrize("source, title, text", [
    (RECORD, "戊测试", "根据询问笔录（编号：BL-A-008），戊测试向林合成退款金额为 600.00 元。"),
    (RECORD, "戊测试", "戊测试说退了 600.00 元。"),
    (PROJECT, "QH-A-739", "- **项目代号**：QH-A-739\n- **项目预算**：560,000.00 元"),
    (PROJECT, "QH-A-739", "该项目的整体预算设定为人民币 560,000.00 元。此预算金额是项目规划与执行的重要财务基准。"),
    (PROJECT, "QH-A-739", "项目总预算为 560,000.00 元。"),
    (CONTRACT, "借款合同", "## 借款金额\n甲方向乙方出借人民币 120,000.00 元（大写：壹拾贰万元整）。"),
    (TWO, "HT-A-002", "借款金额：80,000.00 元"),
    (RECORD, "款项退回", "### 关于 丁测试 的款项退回\n- 回答内容：退过一次，金额是 36,000.00 元，日期为 2026-03-12。\n"
                         "### 关于 戊测试 向 林合成 的退款\n- 回答内容：戊测试说退了 600.00 元。"),
    (RECORD, "戊测试", "戊测试说退了 600.00 元。\n\n## 待核信息\n- 戊测试所述退款金额是否已实际到账。"),
    (RECEIPT, "借款交付", "借款交付: 指借款人将约定款项通过特定方式（如银行转账）转移给贷款人的行为。\n\n"
                          "今收到林合成交来借款人民币 120,000.00 元。\n收款人：周测试"),
    (PROJECT, "项目概况", "根据项目概况记载，该项目的整体预算设定为人民币 560,000.00 元。\n\n| 项目要素 | 详情 |\n|---|---|\n| 项目预算 | 560,000.00 元 |"),
])
def test_a_right_amount_beside_others_is_published(tmp_path, source, title, text):
    page = shown(tmp_path, source, title, text)
    assert not page.get("excerpt") and page["editable"], page.get("risk")


@pytest.mark.parametrize("source, title, text", [
    (RECORD, "戊测试", "戊测试向林合成退款金额为 601.00 元。"),               # digit
    (RECORD, "戊测试", "戊测试向林合成退款金额为 600.00 美元。"),             # currency
    (RECORD, "戊测试", "戊测试向林合成退款金额为 600.00 万元。"),             # unit
    (RECORD, "戊测试", "戊测试说退了 600.00 元。该金额单位为美元。"),         # unit, a sentence later
    (RECORD, "戊测试", "戊测试说退了 600.00 元。\n\n以上金额应为美元。"),     # and a paragraph later
    (RECORD, "戊测试", "林合成向戊测试退款金额为 600.00 元。"),               # direction
    (RECORD, "戊测试", "戊测试向林合成退款 36,000.00 元。"),                  # the other person's amount
    (RECORD, "戊测试", "丁测试向林合成退款 600.00 元。"),                     # the other person
    (RECORD, "丁测试", "退款金额：600.00 元"),                                # the other person's page
    (RECORD, "戊测试", "戊测试于 2026-03-12 退给林合成 600.00 元。"),         # the other payment's date
    (RECORD, "戊测试", "合计退款 600.00 元。"),                               # a total nobody stated
    (RECORD, "款项退回", "共退回 36,600.00 元。"),
    (PROJECT, "QH-A-739", "项目预算：560,000.01 元"),
    (PROJECT, "QH-A-739", "项目预算：560,000.00 美元"),
    (PROJECT, "QH-A-739", "项目预算：560,000.00 万元"),
    (PROJECT, "QH-A-739", "项目余额：560,000.00 元"),
    (PROJECT, "QH-A-739", "第一阶段预算：560,000.00 元"),
    (CONTRACT, "借款合同", "乙方向甲方出借人民币 120,000.00 元。"),
    (CONTRACT, "借款合同", "甲方向乙方出借人民币 500.00 元。"),
    (CONTRACT, "逾期违约金", "违约金 120,000.00 元。"),
    (CONTRACT, "逾期违约金", "逾期支付违约金 500.00 元。"),                   # without "each day"
    (TWO, "HT-A-001", "借款金额：80,000.00 元"),                              # the second contract's amount
    (TWO, "说明", "HT-A-001 借款金额：80,000.00 元"),
    (RECORD, "款项退回", "### 关于 戊测试 的款项退回\n- 回答内容：退过一次，金额是 36,000.00 元，日期为 2026-03-12。"),
    (RECORD, "款项退回", "### 关于 林合成 向 戊测试 的退款\n- 回答内容：戊测试说退了 600.00 元。"),
    (RECORD, "款项退回", "### 关于 周测试 的款项退回\n- 回答内容：退过一次，金额是 36,000.00 元，日期为 2026-03-12。"),
    (RECORD, "款项退回", "- 询问内容：周测试是否退回过款项？\n- 回答内容：退过一次，金额是 36,000.00 元，日期为 2026-03-12。"),
    (RECEIPT, "借款交付", "今收到林合成交来借款人民币 120,000.00 元。\n日期：2026-03-03"),
    (CONTRACT, "借款合同", "借款人（乙方）：戊测试\n甲方向乙方出借人民币 120,000.00 元（大写：壹拾贰万元整）。"),
    (PROJECT, "QH-A-739", "项目预算：560,000.00 元。此每月预算金额是重要基准。"),
    (RECORD, "戊测试", "戊测试说退了 600.00 元。\n- 戊测试退款已实际到账。"),
    (RECEIPT, "借款交付", "今收到林合成交来借款人民币 120,000.00 元。\n收款人：林合成"),
    (RECEIPT, "借款交付", "借款交付: 指周测试将款项转移给林合成的行为。\n\n今收到林合成交来借款人民币 120,000.00 元。"),
    (PROJECT, "项目概况", "| 项目 | 预算（万元） |\n|---|---|\n| 项目预算 | 560,000.00 元 |"),
    ("甲方支付 12 元，乙方支付 9 元。", "付款", "甲方支付 9 元。"),
    ("其他合同总额：12 元\n押金：3 元", "合同", "合同总额：12 元"),       # a word of the line left out
    (TWO, "说明", "借款金额：80,000.00 元"),                                  # no contract named
])
def test_a_wrong_or_misplaced_amount_is_held_back(tmp_path, source, title, text):
    page = shown(tmp_path, source, title, text)
    assert page["pending"] and page["excerpt"] and page["draft"] == text


def test_one_right_line_does_not_carry_a_wrong_one(tmp_path):
    page = shown(tmp_path, RECORD, "戊测试", "戊测试说退了 600.00 元。\n\n丁测试退了 600.00 元。")
    assert page["excerpt"] and page["risk"] == "amount"


def test_an_amount_outside_the_cited_part_proves_nothing(tmp_path):
    view = summary([document(tmp_path, 1, "原件.txt", RECORD.encode())], "戊测试说退了 600.00 元。")
    doc = view["documents"][0]
    doc["chunks"][0]["content"] = doc["chunks"][0]["content"].split("问：戊测试")[0]
    page, = review.project(view, tmp_path, workspace=True)["pages"]
    assert page["excerpt"] and page["risk"] == "amount"


def test_a_unit_missing_in_the_original_is_not_filled_in(tmp_path):
    assert shown(tmp_path, "运输费\n金额：1,250.50", "运输费", "金额：1,250.50 元")["risk"] == "amount"
