"""A page with the right amount is published although the original holds other amounts. A wrong one is not."""
from io import BytesIO

from openpyxl import Workbook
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


# What a draft may not move: a party, a date, an account, a project or a column beside an amount.
TWOCO = "甲辰贸易有限公司\n合同金额：120,000.00 元\n\n云帆物流有限公司\n押金：3,000.00 元"
PROJ = ["滨江花园项目\n工程款：560,000.00 元\n设计费：20,000.00 元", "城南学校项目\n监理费：30,000.00 元"]
PAY = "转账凭证\n付款方：张伟\n收款方：李娜\n转账金额：500.00 元\n手续费：5.00 元"
DEBT = "笔录\n张伟欠李娜 600.00 元。\n王强欠赵敏 800.00 元。"
RENT = "租赁合同\n出租方：王强，承租方：李敏，月租金 3,000.00 元。\n押金 6,000.00 元。"
GUAR = "说明\n由王强担保，李敏借款 50,000.00 元。\n利息 200.00 元。"
DATES = "说明\n2026-03-12 签订，2026-04-01 到期，货款 5,000.00 元。\n运费 300.00 元。"
ACC = "说明\n从 6222000000000001 转到 6222000000000002 共 500.00 元。\n手续费 5.00 元。"
TAB = "| 姓名 | 借款 | 还款 |\n|---|---|---|\n| 张伟 | 600.00 元 | 300.00 元 |\n| 李娜 | 800.00 元 | 100.00 元 |"
RECV = "说明\n张伟收到李娜 600.00 元。\n王强收到赵敏 800.00 元。"
RECEIV = "对账单\n甲辰公司应收云帆公司 600.00 元。\n甲辰公司应付海川公司 800.00 元。"
ORDER = "采购合同\n买方：甲辰公司\n卖方：云帆公司\n签订日期：2026-03-01\n交货日期：2026-04-01\n货款：80,000.00 元\n运费：1,200.00 元"
SUM = "费用说明\n设计费 20,000.00 元，监理费 30,000.00 元，合计 50,000.00 元。"
LOANS = "| 借款人 | 借款日期 | 还款日期 | 借款金额 |\n|---|---|---|---|\n| 张伟 | 2026-01-05 | 2026-02-05 | 600.00 元 |\n| 李娜 | 2026-01-08 | 2026-03-08 | 800.00 元 |"
STAT = "| 收款人 | 金额 | 状态 |\n|---|---|---|\n| 张伟 | 600.00 元 | 已退回 |\n| 李娜 | 800.00 元 | 成功 |"
MISPLACED = [
 (TWOCO, "合同", "## 甲辰贸易有限公司\n押金：3,000.00 元"),
 (TWOCO, "甲辰贸易有限公司", "押金：3,000.00 元"),
 (TWOCO, "合同", "甲辰贸易有限公司押金 3,000.00 元。"),
 (PROJ, "滨江花园项目", "监理费：30,000.00 元"),
 (PROJ, "项目", "## 滨江花园项目\n- 监理费：30,000.00 元"),
 (PAY, "转账", "付款人：李娜\n收款人：张伟\n转账金额：500.00 元"),
 (PAY, "转账", "李娜向张伟转账 500.00 元。"),
 (PAY, "转账", "- 付款方为李娜\n- 收款方为张伟\n- 转账金额：500.00 元"),
 (PAY, "转账", "转账金额：500.00 元。付款方是李娜。"),
 (DEBT, "欠款", "李娜欠张伟 600.00 元。"),
 (DEBT, "欠款", "张伟欠赵敏 600.00 元。"),
 (RENT, "租赁", "出租方：李敏，承租方：王强，月租金 3,000.00 元。"),
 (RENT, "租赁", "出租方李敏、承租方王强，月租金 3,000.00 元。"),
 (GUAR, "借款", "由李敏担保，王强借款 50,000.00 元。"),
 (DATES, "货款", "2026-04-01 签订，2026-03-12 到期，货款 5,000.00 元。"),
 (ACC, "转账", "从 6222000000000002 转到 6222000000000001 共 500.00 元。"),
 (TAB, "借款", "| 姓名 | 还款 | 借款 |\n|---|---|---|\n| 张伟 | 600.00 元 | 300.00 元 |"),
 (TAB, "借款", "| 姓名 | 利息 | 罚款 |\n|---|---|---|\n| 张伟 | 600.00 元 | 300.00 元 |"),
 (TAB, "借款", "| 姓名 | 借款 | 还款 |\n|---|---|---|\n| 李娜 | 600.00 元 | 300.00 元 |"),
 (TAB, "借款", "张伟还款 600.00 元。"),
 (RECV, "收款", "李娜收到张伟 600.00 元。"),
 (RECEIV, "对账", "云帆公司应收甲辰公司 600.00 元。"),
 (RECEIV, "对账", "甲辰公司应付云帆公司 600.00 元。"),
 (PAY + "\n日期：2026-03-02", "转账", "转账金额：500.00 元\n转账日期：2026-03-03"),
 (PAY + "\n日期：2026-03-02", "转账", "转账金额：500.00 元。该笔转账发生于 2026-05-09。"),
 (PAY, "转账", "## 手续费\n金额：500.00 元"),
 (PAY, "转账", "## 手续费\n500.00 元"),
 (PAY, "转账", "转账金额：500.00 元\n款项性质：工资"),
 ("笔录\n问：张伟借了多少？\n答：600.00 元。\n问：李娜借了多少？\n答：800.00 元。", "李娜", "李娜借了 600.00 元。"),
 ("笔录\n问：张伟借了多少？\n答：600.00 元。\n问：李娜借了多少？\n答：800.00 元。", "笔录", "## 李娜\n答：600.00 元。"),
 ("清单\n购买 3 台，共 2 批，货款 500.00 元。\n运费 20.00 元。", "货款", "购买 2 台，共 3 批，货款 500.00 元。"),
 ("笔录\n张伟说李娜退了 600.00 元。\n利息 20.00 元。", "退款", "李娜说张伟退了 600.00 元。"),
 ("费用\n三月租金 3,000.00 元。\n四月租金 3,500.00 元。", "租金", "四月租金 3,000.00 元。"),
 ("笔录\n张伟拒绝支付 600.00 元。\n利息 20.00 元。", "付款", "张伟支付 600.00 元。"),
 ("笔录\n张伟在李娜见证下支付王强 600.00 元。\n利息 20.00 元。", "付款", "李娜在张伟见证下支付王强 600.00 元。"),
 ("笔录\n张伟通过李娜账户支付货款 600.00 元。\n利息 20.00 元。", "付款", "李娜通过张伟账户支付货款 600.00 元。"),
 ("合同\n买方张伟，卖方李娜，价款 600.00 元。\n定金 20.00 元。", "价款", "买方李娜，卖方张伟，价款 600.00 元。"),
 (TWOCO, "合同", "**甲辰贸易有限公司**\n- 押金：3,000.00 元"), (TWOCO, "合同", "甲辰贸易有限公司：\n\n押金为 3,000.00 元。"), (TWOCO, "合同", "甲辰贸易有限公司是客户。押金：3,000.00 元"),
 (TWOCO, "合同", "## 甲辰贸易有限公司\n### 押金\n3,000.00 元"), (TWOCO, "甲辰公司", "押金：3,000.00 元"), (TWOCO, "合同", "| 公司 | 押金 |\n|---|---|\n| 甲辰贸易有限公司 | 3,000.00 元 |"),
 (TWOCO, "合同", "云帆物流有限公司的合同金额：120,000.00 元"),
 (ORDER, "采购合同", "签订日期：2026-04-01\n货款：80,000.00 元"), (ORDER, "采购合同", "买方：云帆公司\n货款：80,000.00 元"), (ORDER, "采购合同", "云帆公司向甲辰公司采购，货款为 80,000.00 元。"),
 (ORDER, "采购合同", "交货日期：2026-03-01，货款：80,000.00 元"), (ORDER, "运费", "金额：80,000.00 元"), (ORDER, "采购合同", "## 运费\n- 80,000.00 元"),
 (SUM, "费用", "监理费 20,000.00 元，设计费 30,000.00 元。"), (SUM, "设计费", "30,000.00 元"),
 (LOANS, "张伟", "张伟于 2026-02-05 借款 600.00 元。"), (LOANS, "张伟", "张伟于 2026-01-08 借款 600.00 元。"), (LOANS, "借款", "| 借款人 | 还款日期 | 借款金额 |\n|---|---|---|\n| 张伟 | 2026-01-05 | 600.00 元 |"),
 (LOANS, "李娜", "借款金额：600.00 元"), (LOANS, "借款", "## 李娜\n- 借款金额：600.00 元"),
 (STAT, "张伟", "张伟收款 600.00 元。"), (STAT, "张伟", "张伟收款 600.00 元，状态为成功。"), (STAT, "收款", "| 收款人 | 金额 | 状态 |\n|---|---|---|\n| 张伟 | 600.00 元 | 成功 |"),
 (PROJ, "城南学校项目", "工程款：560,000.00 元"), (PROJ, "项目", "滨江花园项目的监理费为 30,000.00 元。"), (PROJ, "项目", "滨江花园项目费用如下。\n- 监理费：30,000.00 元"),
 (CONTRACT, "借款合同", "出借人（甲方）：周测试\n甲方向乙方出借人民币 120,000.00 元（大写：壹拾贰万元整）。"), (CONTRACT, "借款合同", "林合成向周测试借款 120,000.00 元。"),
 (DATES, "货款", "2026-04-01 签订，货款 5,000.00 元。"), (DATES, "货款", "签订 2026-04-01，到期，货款 5,000.00 元。"),
 (RENT, "李敏", "月租金收入 3,000.00 元。"), (RENT, "租赁合同", "王强承租，月租金 3,000.00 元。"),
]


def shown_all(folder, sources, title, text):
    sources = sources if isinstance(sources, list) else [sources]
    view = summary([document(folder, i, f"原件{i}.txt", source.encode()) for i, source in enumerate(sources, 1)], text)
    view["pages"][0]["title"] = title
    page, = review.project(view, folder, workspace=True)["pages"]
    return page


@pytest.mark.parametrize("sources, title, text", MISPLACED)
def test_what_stands_beside_an_amount_cannot_change_its_place(tmp_path, sources, title, text):
    page = shown_all(tmp_path, sources, title, text)
    assert page["excerpt"] and page["draft"] == text


IN_PLACE = [
 (PAY, "转账凭证", "付款方：张伟\n收款方：李娜\n转账金额：500.00 元\n手续费：5.00 元"),
 (PAY, "转账凭证", "- 转账金额：500.00 元"), (PAY, "转账", "转账金额为 500.00 元，手续费为 5.00 元。"),
 (TWOCO, "云帆物流有限公司", "押金：3,000.00 元"), (TWOCO, "甲辰贸易有限公司", "合同金额为 120,000.00 元。"),
 (TWOCO, "合同", "## 甲辰贸易有限公司\n- 合同金额：120,000.00 元\n## 云帆物流有限公司\n- 押金：3,000.00 元"),
 (PROJ, "滨江花园项目", "工程款：560,000.00 元\n设计费：20,000.00 元"), (PROJ, "城南学校项目", "监理费：30,000.00 元"),
 (PROJ, "项目费用", "## 滨江花园项目\n- 工程款：560,000.00 元\n## 城南学校项目\n- 监理费：30,000.00 元"),
 (DEBT, "欠款", "张伟欠李娜 600.00 元。"), (DEBT, "王强", "王强欠赵敏 800.00 元。"),
 (RENT, "租赁合同", "出租方：王强，承租方：李敏，月租金 3,000.00 元。"), (RENT, "押金", "押金为 6,000.00 元。"),
 (GUAR, "借款", "李敏借款 50,000.00 元，由王强担保。"), (GUAR, "利息", "利息为 200.00 元。"),
 (DATES, "货款", "2026-03-12 签订，2026-04-01 到期，货款 5,000.00 元。"),
 (ACC, "转账", "从 6222000000000001 转到 6222000000000002 共 500.00 元。"), (ACC, "手续费", "手续费为 5.00 元。"),
 (TAB, "借款", "| 姓名 | 借款 | 还款 |\n|---|---|---|\n| 张伟 | 600.00 元 | 300.00 元 |"), (TAB, "张伟", "- 借款：600.00 元\n- 还款：300.00 元"),
 (RECV, "收款", "张伟收到李娜 600.00 元。"),
 (ORDER, "采购合同", "## 合同概况\n- 买方：甲辰公司\n- 卖方：云帆公司\n- 签订日期：2026-03-01\n- 货款：80,000.00 元\n- 运费：1,200.00 元"),
 (SUM, "费用说明", "设计费 20,000.00 元，监理费 30,000.00 元，合计 50,000.00 元。"), (SUM, "费用说明", "- 设计费：20,000.00 元\n- 监理费：30,000.00 元\n- 合计：50,000.00 元"),
 (LOANS, "借款", "| 借款人 | 借款日期 | 借款金额 |\n|---|---|---|\n| 李娜 | 2026-01-08 | 800.00 元 |"),
 (STAT, "李娜", "李娜收款 800.00 元，状态为成功。"), (STAT, "收款", "| 收款人 | 金额 | 状态 |\n|---|---|---|\n| 张伟 | 600.00 元 | 已退回 |"),
]


@pytest.mark.parametrize("sources, title, text", IN_PLACE)
def test_what_stands_beside_an_amount_in_the_original_is_published(tmp_path, sources, title, text):
    page = shown_all(tmp_path, sources, title, text)
    assert not page.get("excerpt"), page["risk"]


def file_page(folder, name, data, title, text):
    doc = document(folder, 1, name, data)
    view = summary([doc], text)
    view["pages"][0].update(title=title, source_refs=[c["knowledge_id"] for c in doc["chunks"]],
                            chunk_refs=[c["id"] for c in doc["chunks"]])
    page, = review.project(view, folder, workspace=True)["pages"]
    return page


def book(*sheets):
    made = Workbook()
    made.remove(made.active)
    for name, rows in sheets:
        sheet = made.create_sheet(name)
        for row in rows:
            sheet.append(row)
    stream = BytesIO()
    made.save(stream)
    return stream.getvalue()


COSTS = [["项目", "金额", "说明"], ["设备租赁费", "8,500.00", "三个月"], ["运输费", "1,250.50", "往返两次"], ["合计", "9,750.50", ""]]
LEDGER = "交易时间,付款方,收款方,交易金额\n2026-03-02,周测试,林合成,1250.50\n2026-03-04,赵样例,林合成,80.00\n"


@pytest.mark.parametrize("name, data, title, text", ids=lambda value: "" if isinstance(value, bytes) else None, argvalues=[
    ("费用.xlsx", book(("费用", COSTS), ("押金", [["名称", "金额"], ["设备押金", "3,000.00"]])), "运输费", "- 金额：1,250.50 元\n- 说明：用于支付往返两次的运输服务"),
    ("费用.xlsx", book(("费用", [["单位：元"], *COSTS])), "运输费", "金额：1,250.50 元"),
    ("费用.xlsx", book(("费用", [["项目", "金额（元）"], *(row[:2] for row in COSTS[1:])])), "运输费", "金额：1,250.50 元"),
    ("费用.xlsx", book(("费用", [["项目", "金额", "币种"], ["运输费", "1,250.50", "CNY"], ["餐费", "80.00", "人民币"]])), "运输费", "金额：1,250.50 元"),
    ("流水.csv", LEDGER.encode(), "周测试", "周测试向林合成付款的交易金额为 1,250.50 元。"),
    ("费用.md", "| 项目 | 金额 |\n|---|---|\n| 运输费 | 1,250.50 |\n| 餐费 | 80.00 |\n".encode(), "运输费", "金额：1,250.50 元"),
])
def test_a_table_amount_without_a_unit_is_yuan(tmp_path, name, data, title, text):
    page = file_page(tmp_path, name, data, title, text)
    assert not page.get("excerpt") and page["editable"], page.get("risk")


@pytest.mark.parametrize("name, data, title, text", ids=lambda value: "" if isinstance(value, bytes) else None, argvalues=[
    *(("费用.xlsx", book(("费用", COSTS)), *wrong) for wrong in (
        ("运输费", "金额：1,250.05 元"), ("运输费", "金额：1,250.50 美元"), ("运输费", "金额：1,250.50 万元"),
        ("运输费", "金额：8,500.00 元"), ("运输费", "金额：9,750.50 元"), ("说明", "金额：1,250.50 元"), ("运输费", "合计金额：1,250.50 元"))),
    ("费用.xlsx", book(("费用", [["单位：万元"], *COSTS])), "运输费", "金额：1,250.50 元"),
    ("费用.xlsx", book(("费用", COSTS), ("说明", [["本表金额以万元计"]])), "运输费", "金额：1,250.50 元"),     # another sheet
    ("费用.xlsx", book(("费用（美元）", COSTS)), "运输费", "金额：1,250.50 元"),                              # the sheet's name
    ("费用_USD.xlsx", book(("费用", COSTS)), "运输费", "金额：1,250.50 元"),                                  # the file's name
    ("费用.xlsx", book(("费用", [["项目", "金额（万元）"], *(row[:2] for row in COSTS[1:])])), "运输费", "金额：1,250.50 元"),
    ("费用.xlsx", book(("费用", [["项目", "金额", "币种"], ["运输费", "1,250.50", "HKD"], ["餐费", "80.00", "CNY"]])), "运输费", "金额：1,250.50 元"),
    ("费用.xlsx", book(("费用", [["项目", "金额", "币种"], ["运输费", "1,250.50", ""], ["餐费", "80.00", "CNY"]])), "运输费", "金额：1,250.50 元"),
    ("费用.xlsx", book(("费用", [["项目", "外币金额"], ["运输费", "1,250.50"]])), "运输费", "金额：1,250.50 元"),
    ("费用.xlsx", book(("费用", [["项目", "数量"], ["运输费", "1,250.50"]])), "运输费", "金额：1,250.50 元"),   # no amount column
    ("费用.xlsx", book(("费用", [["项目", "金额"], ["运输费", "1,250.50"], ["运输费", "80.00"]])), "运输费", "金额：80.00 元"),
    ("流水.csv", LEDGER.encode(), "周测试", "林合成向周测试付款的交易金额为 1,250.50 元。"),
    ("流水.csv", LEDGER.encode(), "周测试", "周测试向林合成付款的交易金额为 80.00 元。"),
    ("费用.txt", "运输费\n金额：1,250.50".encode(), "运输费", "金额：1,250.50 元"),                            # free text
])
def test_a_table_amount_with_another_or_an_unclear_unit_is_held_back(tmp_path, name, data, title, text):
    page = file_page(tmp_path, name, data, title, text)
    assert page["excerpt"] and page["risk"] == "amount"


def test_a_currency_shown_only_by_the_cell_format_is_not_taken_for_yuan(tmp_path):
    made = Workbook()
    for row in (["项目", "金额"], ["运输费", "1,250.50"], ["餐费", 80]):
        made.active.append(row)
    made.active["B3"].number_format = '"$"#,##0.00'
    stream = BytesIO()
    made.save(stream)
    assert file_page(tmp_path, "费用.xlsx", stream.getvalue(), "运输费", "金额：1,250.50 元")["risk"] == "amount"


def test_a_unit_missing_in_free_text_is_not_filled_in(tmp_path):
    assert shown(tmp_path, "运输费\n金额：1,250.50", "运输费", "金额：1,250.50 元")["risk"] == "amount"
