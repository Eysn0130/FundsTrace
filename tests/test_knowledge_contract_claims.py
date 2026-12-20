"""Synthetic contract records for both retrieved answers and question-free Wiki claims."""
import pytest

from knowledge_fixtures import SECOND, document
from test_knowledge_amount_roles import check
from test_knowledge_citation_binding import split_doc, verify
from test_knowledge_reference_scope import check as check_files


AMOUNTS = "合同001金额100元，合同002金额900元。"
PAYMENTS = "合同K7，甲方已支付12元给乙方。合同K8，丙方已支付90元给丁方。"


@pytest.mark.parametrize("header,correct,wrong", [
    ("价款（元）", "100", "900"),
    ("合同金额（万元）", "0.01", "0.09"),
    ("实付（美元）", "25.50", "100"),
    ("实付金额（美元）", "25.50", "25.50元"),
    ("支付金额（USD）", "25.50", "25.50万元"),
])
def test_cells_have_a_role_scale_and_record_even_before_the_id(tmp_path, header, correct, wrong):
    doc = document(tmp_path, 1, "清单.txt", (AMOUNTS + "合同001已支付25.50美元。").encode())
    for value, ok in [(correct, True), (wrong, False)]:
        claim = f"| {header} | 合同编号 |\n| ---: | --- |\n| **{value}** | 001 |"
        check(tmp_path, doc, "合同001情况？", claim, ok)


def test_a_separate_currency_column_cannot_be_ignored(tmp_path):
    doc = document(tmp_path, 1, "清单.txt", AMOUNTS.encode())
    for currency, ok in [("人民币", True), ("美元", False)]:
        claim = f"| 合同编号 | 币种 | 价款 |\n| --- | --- | ---: |\n| 001 | {currency} | 100 |"
        check(tmp_path, doc, "合同001金额？", claim, ok)


@pytest.mark.parametrize("heading", ["### 合同001", "合同001：", "合同001金额如下："])
def test_heading_can_own_its_list_but_not_the_next_record(tmp_path, heading):
    doc = document(tmp_path, 1, "清单.txt", AMOUNTS.encode())
    for first, second, ok in [(100, 900, True), (900, 900, False), (100, 100, False)]:
        text = f"《清单.txt》\n{heading}\n- 金额：{first}元\n### 合同002\n- 金额：{second}元"
        check_files(tmp_path, [doc], "合同001和合同002金额？", text, accepted=ok)
    check(tmp_path, doc, "", "### 合同001和合同002\n- 金额：900元", False)


@pytest.mark.parametrize("role", [
    "已支付12元；收款人为{}", "已支付12元。\n收款单位：{}", "已付款12元。该笔款项由{}收取",
    "已支付12元，最终收款方为{}", "已支付12元，{}收款", "的收款方是{}", "甲方已向{}付款", "的款项由{}收取",
])
def test_only_the_local_recipient_is_supported(tmp_path, role):
    doc = document(tmp_path, 1, "支付.txt", PAYMENTS.encode())
    for payee, ok in [("乙方", True), ("丁方", False), ("甲方", False)]:
        check(tmp_path, doc, "合同K7收款方是谁？", "合同K7" + role.format(payee) + "。", ok)


def test_same_contract_different_payments_cannot_be_joined(tmp_path):
    doc = document(tmp_path, 1, "支付.txt", PAYMENTS.replace("K8", "K7").encode())
    check(tmp_path, doc, "", "合同K7已支付12元；付款人为甲方。收款人为乙方。", True)
    check(tmp_path, doc, "", "合同K7已支付12元；付款人为甲方。收款人为丁方。", False)
    check(tmp_path, doc, "", "合同K7的收款方是丁方。", False)


@pytest.mark.parametrize("result", [
    "已于上月入账", "已退款到账", "已全部入账", "已足额入账", "已于昨日到账", "已于12月1日到账", "已收到全额退款", "已结清",
])
def test_missing_receipt_is_not_a_result(tmp_path, result):
    doc = document(tmp_path, 1, *SECOND)
    check(tmp_path, doc, "登记编号 QH-RX-739 是否到账？", "登记编号 QH-RX-739 退款" + result + "。", False)


@pytest.mark.parametrize("receipt,claim,ok", [
    ("已全额到账", "已全部入账", True), ("已足额入账", "已到账", True),
    ("已部分到账", "已全额入账", False), ("已到账", "已全额入账", False),
    ("已于昨日到账", "已于昨日入账", True), ("已于昨日到账", "已于今日到账", False),
    ("未全额到账", "已全额入账", False), ("无法确认已全额到账", "已全额入账", False),
    ("已部分到账20元", "已全部到账20元", False),
    ("退款已全额到账100元", "退款已足额入账100元", True),
    ("退款已全额到账100元", "退款已足额入账200元", False),
])
def test_extent_and_time_must_come_from_the_target_receipt(tmp_path, receipt, claim, ok):
    raw = f"合同001{receipt}。合同002已全额到账。"
    doc = document(tmp_path, 1, "进度.txt", raw.encode())
    check(tmp_path, doc, "合同001是否到账？", f"合同001{claim}。", ok)


@pytest.mark.parametrize("suffix", ["资料来源：", "出自", "**原文**：", ""])
@pytest.mark.parametrize("separator", ["。", "。\n"])
def test_closing_source_belongs_to_the_preceding_claim(tmp_path, suffix, separator):
    docs = [document(tmp_path, 1, "甲合同.txt", "合同001金额100元。".encode()),
            document(tmp_path, 2, "乙合同.txt", "合同002金额900元。".encode())]
    for left, right, ok in [("甲", "乙", True), ("乙", "甲", False)]:
        text = (f"合同001金额100元{separator}{suffix}《{left}合同.txt》。\n"
                f"合同002金额900元{separator}{suffix}《{right}合同.txt》。")
        check_files(tmp_path, docs[::-1], "合同001和合同002金额？", text, accepted=ok)


def test_part_aliases_in_closing_sources_remain_distinct(tmp_path):
    doc = split_doc(tmp_path)
    chunks = [(doc, chunk) for chunk in reversed(doc["chunks"])]
    for swap in [False, True]:
        first, second = [p["engine_name"] for p in (doc["parts"][::-1] if swap else doc["parts"])]
        text = f"AA-100 金额100元。资料来源：《{first}》。\nBB-200 金额900元。原文：《{second}》。"
        verify(tmp_path, [doc], chunks, "AA-100 和 BB-200 的金额？", text, answer_ok=not swap,
               page_ok=not swap, displayed=text.replace(first, doc["name"]).replace(second, doc["name"]))


@pytest.mark.parametrize("left,right", [
    ("金额100元", "已支付25元"), ("已部分到账", "已全额到账"), ("的收款人是乙方", "的收款人是丁方"),
])
def test_multiple_attributions_in_one_sentence(tmp_path, left, right):
    docs = [document(tmp_path, 1, "甲.txt", f"合同001{left}。".encode()),
            document(tmp_path, 2, "乙.txt", f"合同002{right}。".encode())]
    for a, b, ok in [("甲", "乙", True), ("乙", "甲", False)]:
        text = f"合同001{left}。资料来源：《{a}.txt》，合同002{right}，出自《{b}.txt》。"
        check_files(tmp_path, docs, "合同001和合同002的情况？", text, accepted=ok)


def test_table_separates_price_from_payment_and_checks_currency(tmp_path):
    source = "合同001价款100元，已支付25元。合同002价款900元，已支付100元。"
    doc = document(tmp_path, 1, "清单.txt", source.encode())
    for paid, currency, ok in [(25, "CNY", True), (100, "CNY", False), (25, "USD", False)]:
        claim = ("|合同编号|价款/元|实付（元）|币种|\n|---|---:|---:|---|\n"
                 f"|001|100|{paid}|{currency}|\n|002|900|100|CNY|")
        check(tmp_path, doc, "合同001和合同002情况？", claim, ok)


def test_ambiguous_references_and_unrelated_source_lines_are_not_proof(tmp_path):
    doc = document(tmp_path, 1, "凭证.txt", "合同001\n金额100元。合同002金额900元。".encode())
    check(tmp_path, doc, "", "### 合同001\n- 金额：100元", False)
    doc = document(tmp_path, 2, "支付.txt", PAYMENTS.encode())
    check(tmp_path, doc, "", "合同K7已支付12元，合同K8已支付90元。该笔收款人是丁方。", False)
    check(tmp_path, doc, "", "### 合同K7\n* 已支付**12**元\n* 收款人为乙方", True)
    check(tmp_path, doc, "", "### 合同K7\n* 已支付**12**元\n* 收款人为丁方", False)


def test_short_answer_keeps_role_and_sign_from_the_question(tmp_path):
    doc = document(tmp_path, 1, "支付.txt", PAYMENTS.encode())
    for side, answer, ok in [("收", "乙方", True), ("收", "丁方", False), ("付", "乙方", False)]:
        check_files(tmp_path, [doc], f"合同K7的{side}款人是谁？", answer, accepted=ok, published=True)
    doc = document(tmp_path, 2, "价格.txt", AMOUNTS.encode())
    check(tmp_path, doc, "合同001金额？", "- 100元。", False)
    check(tmp_path, doc, "", "### 合同001实付\n- 金额：100元。", False)
    check(tmp_path, doc, "", "|合同编号|价款（万元）|币种|\n|---|---:|---|\n|001|0.01|人民币|", True)


def test_a_missing_receipt_does_not_name_a_bank_as_payee(tmp_path):
    doc = document(tmp_path, 1, *SECOND)
    text = "登记编号 QH-RX-739 尚未收到收款方银行入账回单，不能确认是否实际到账。"
    check(tmp_path, doc, "登记编号 QH-RX-739 的情况？", text, True)
