"""A conclusion that names the record, followed by its evidence quoted without repeating the identifier."""
import pytest

from app.services.knowledge import evidence
from knowledge_fixtures import document
from test_knowledge_citation_binding import _reply


SOURCE = ("青禾试点退款补充登记\n\n登记编号 QH-RX-739，原订单为 QH-0071。\n"
          "本次退款申请登记的金额为人民币 8600.00 元。登记日期为 2026 年 11 月 8 日。\n"
          "审核人员尚未收到收款方银行入账回单，不能确认是否实际到账。\n")
OTHER = "登记编号 QH-RX-740，原订单为 QH-0072。\n本次退款申请登记的金额为人民币 5000.00 元。\n"
QUESTION = "退款申请 QH-RX-739 申请了多少钱？现在能认定退款已经到账吗？"
STATED = "退款申请 QH-RX-739 申请的金额为 **人民币 8600.00 元**。"


GUIDE = "# 退款办理指引\n\n登记只证明收到了申请，不能证明退款已到账。如果缺少银行入账回单，结论应为“无法确认到账”。\n"
RULE = "文件《办理指引.md》中规定：“登记只证明收到了申请，不能证明退款已到账”。\n\n"
QUOTED = "*   依据：文件《补充登记.txt》中明确记载：“本次退款申请登记的金额为人民币 8600.00 元”。\n"


def check(folder, text, ok, question=QUESTION):
    docs = [document(folder, i, name, body.encode()) for i, (name, body) in enumerate(
        [("补充登记.txt", SOURCE), ("另案登记.txt", OTHER), ("办理指引.md", GUIDE)], 1)]
    shown, _, held = evidence.verified_answer(folder, docs, [_reply(d, d["chunks"][0]) for d in docs], question, text)
    assert held is not ok and (shown == text) is ok


@pytest.mark.parametrize("text", [
    "1.  **申请金额**：" + STATED + "\n    *   **依据**：文件《补充登记.txt》中明确记载：“本次退款申请登记的金额为人民币 8600.00 元”。"
    "\n\n2.  **是否到账**：**无法确认退款已经到账**。\n\n综上所述，申请金额为 8600.00 元，但根据现有材料，无法认定退款已到账。",
    STATED + "原文：“本次退款申请登记的金额为人民币 8600.00 元”。",
])
def test_the_quoted_evidence_repeats_the_amount_just_stated(tmp_path, text):
    check(tmp_path, text, True)


@pytest.mark.parametrize("tail", [
    "本次退款申请登记的金额为人民币 5000.00 元。",
    "本次退款申请登记的金额为人民币 8600.01 元。",
    "本次退款申请登记的金额为 8600.00 美元。",
    "已退款人民币 8600.00 元。",
    "文件《另案登记.txt》中记载：“本次退款申请登记的金额为人民币 8600.00 元”。",
])
def test_anything_but_an_exact_repeat_is_still_held(tmp_path, tail):
    check(tmp_path, STATED + tail, False)


def test_a_repeat_after_two_records_is_not_assigned_to_either(tmp_path):
    both = "QH-RX-739 申请金额为 8600.00 元，QH-RX-740 申请金额为 5000.00 元。"
    check(tmp_path, both + "本次申请金额为 8600.00 元。", False, "QH-RX-739 和 QH-RX-740 各申请多少？")


def test_a_wrong_statement_is_not_proven_by_repeating_it(tmp_path):
    wrong = STATED.replace("8600.00", "9600.00")
    check(tmp_path, wrong + "原文：“本次退款申请登记的金额为人民币 9600.00 元”。", False)


@pytest.mark.parametrize("closing,ok", [
    ("综上所述，申请金额为 8600.00 元，但无法认定退款已到账。", True),
    ("**综上**，QH-RX-739 申请金额为 8600.00 元。", True),
    ("综上所述，申请金额为 5000.00 元。", False),
    ("综上所述，申请金额为 8600.00 元，退款已到账。", False),
    ("综上所述，申请金额为 8600.00 元。出处：《办理指引.md》", False),
    ("申请金额为 8600.00 元。", False),
])
def test_a_closing_summary_is_checked_against_all_sources_not_the_last_file(tmp_path, closing, ok):
    check(tmp_path, STATED + "\n" + QUOTED + RULE + closing, ok)


BOTH = "QH-RX-739 和 QH-RX-740 各申请了多少？"


@pytest.mark.parametrize("text,ok", [
    ("QH-RX-739 申请金额为 8600.00 元。QH-RX-740 申请金额为 5000.00 元。", True),
    ("QH-RX-739 申请金额为 5000.00 元。QH-RX-740 申请金额为 8600.00 元。", False),
    ("QH-RX-739 申请金额为 8600.00 元。QH-RX-740 申请金额为 8600.00 元。", False),
    # Another record or another file in between ends the carry-over.
    ("QH-RX-739 申请金额为 8600.00 元。QH-RX-740 申请金额为 5000.00 元。原文：“本次退款申请登记的金额为人民币 8600.00 元”。", False),
    ("QH-RX-739 申请金额为 8600.00 元。\n文件《另案登记.txt》中记载：“本次退款申请登记的金额为人民币 8600.00 元”。", False),
])
def test_two_neighbouring_applications_keep_their_own_amounts(tmp_path, text, ok):
    check(tmp_path, text, ok, BOTH)


CITED = ("QH-RX-739 申请金额为 8600.00 元。来源：《补充登记.txt》\n"
         "QH-RX-740 申请金额为 5000.00 元。来源：《另案登记.txt》\n\n")


@pytest.mark.parametrize("closing,question,ok", [
    ("", BOTH, True),
    ("综上所述，QH-RX-739 申请金额为 8600.00 元，QH-RX-740 申请金额为 5000.00 元。", BOTH, True),
    ("综上所述，QH-RX-739 申请金额为 5000.00 元，QH-RX-740 申请金额为 8600.00 元。", BOTH, False),
    ("综上所述，QH-RX-739 申请金额为 5000.00 元。", BOTH, False),
    ("综上所述，申请金额为 8600.00 元。", BOTH, False),
    ("综上所述，申请金额为 8600.00 元和 5000.00 元。", BOTH, False),
    ("综上所述，两份申请合计 13600.00 元。", BOTH, False),
    ("综上所述，QH-RX-739 申请金额为 1234.00 元。", BOTH, False),
    ("综上所述，申请金额为 5000.00 元。", QUESTION, False),
    ("综上所述，申请金额为 8600.00 元。", "退款申请了多少钱？", False),
])
def test_a_summary_never_mixes_two_files(tmp_path, closing, question, ok):
    check(tmp_path, (CITED + closing).strip(), ok, question)
