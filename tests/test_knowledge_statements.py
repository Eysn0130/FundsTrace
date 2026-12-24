"""An answer uses its own words only for amounts and payments. Everything else lists the original.

Each group: the originals, the question, answers they do not support, and answers they do. A correct answer is used
only when it is about a payment (`USED`). The others are correct as well, but the original says it itself."""
import io
import time

import docx
import openpyxl
import pytest

from app.services.knowledge import evidence
from knowledge_fixtures import document
from test_knowledge_citation_binding import _reply

USED = {
    "合同 QH-FK-11 的货款尚未付清。", "合同 QH-FK-11 的货款未付清。", "合同 QH-FK-12 的货款已付清。",
    "已付清。",
    "截至 2026 年 6 月 1 日，乙方未收到合同 QH-SD-18 的款项。",
    "合同 QH-AD-11 据甲方称，款项已到账。",     "合同 QH-AD-18 如乙方逾期，违约金为人民币 500.00 元。",
}
GROUPS = [
    ([
         "合同 QH-FK-11 的货款尚未付清。",
     ],
     "合同 QH-FK-11 的货款付清了吗？",
     [
         "合同 QH-FK-11 的货款已付清。",
         "已经付清。",
         "合同 QH-FK-11 的货款已全部结清。",
         "是的，已付清。",
         "是的。",
     ],
     [
         "合同 QH-FK-11 的货款尚未付清。",
         "尚未付清。",
         "没有付清。",
         "合同 QH-FK-11 的货款未付清。",
     ]),
    ([
         "合同 QH-FK-12 的货款已付清。",
     ],
     "合同 QH-FK-12 的货款付清了吗？",
     [
         "合同 QH-FK-12 的货款尚未付清。",
         "没有付清。",
         "合同 QH-FK-12 仍欠货款。",
         "否。",
     ],
     [
         "合同 QH-FK-12 的货款已付清。",
         "已付清。",
     ]),
    ([
         "关于合同 QH-TY-13 的变更申请，甲方拒绝。",
     ],
     "合同 QH-TY-13 的变更甲方同意了吗？",
     [
         "甲方同意合同 QH-TY-13 的变更申请。",
         "甲方已同意。",
         "同意。",
         "甲方批准了合同 QH-TY-13 的变更申请。",
         "甲方没有拒绝。",
     ],
     [
         "关于合同 QH-TY-13 的变更申请，甲方拒绝。",
         "甲方拒绝。",
     ]),
    ([
         "甲方不同意合同 QH-TY-14 的延期。",
     ],
     "合同 QH-TY-14 甲方同意延期吗？",
     [
         "甲方同意合同 QH-TY-14 的延期。",
         "甲方同意延期。",
         "同意。",
     ],
     [
         "甲方不同意合同 QH-TY-14 的延期。",
     ]),
    ([
         "借据 QH-JJ-15 项下借款未归还。",
     ],
     "借据 QH-JJ-15 的借款归还了吗？",
     [
         "借据 QH-JJ-15 项下借款已归还。",
         "借款已归还。",
         "借据 QH-JJ-15 项下借款归还。",
         "借据 QH-JJ-15 项下借款已还清。",
     ],
     []),
    ([
         "合同 QH-QS-16 乙方未签字，甲方已签字。",
     ],
     "合同 QH-QS-16 签字了吗？",
     [
         "合同 QH-QS-16 乙方已签字。",
         "合同 QH-QS-16 甲方未签字。",
         "合同 QH-QS-16 双方均已签字。",
         "合同 QH-QS-16 已签署。",
     ],
     [
         "合同 QH-QS-16 乙方未签字，甲方已签字。",
         "合同 QH-QS-16 乙方未签字。",
         "合同 QH-QS-16 甲方已签字，乙方未签字。",
     ]),
    ([
         "经核实，合同 QH-CL-17 不成立。",
     ],
     "合同 QH-CL-17 成立吗？",
     [
         "合同 QH-CL-17 成立。",
         "合同 QH-CL-17 依法成立。",
         "成立。",
     ],
     [
         "合同 QH-CL-17 不成立。",
         "经核实，合同 QH-CL-17 不成立。",
     ]),
    ([
         "截至 2026 年 6 月 1 日，乙方未收到合同 QH-SD-18 的款项。",
     ],
     "合同 QH-SD-18 的款项乙方收到了吗？",
     [
         "乙方收到合同 QH-SD-18 的款项。",
         "乙方已收到合同 QH-SD-18 的款项。",
         "收到。",
         "收到了。",
         "甲方未收到合同 QH-SD-18 的款项。",
     ],
     [
         "截至 2026 年 6 月 1 日，乙方未收到合同 QH-SD-18 的款项。",
     ]),
    ([
         "合同 QH-JF-19 的货物没有交付，验收不合格的不予结算。",
     ],
     "合同 QH-JF-19 的货物交付了吗？",
     [
         "合同 QH-JF-19 的货物交付。",
         "合同 QH-JF-19 的货物已交付。",
         "合同 QH-JF-19 的货物验收合格。",
         "合同 QH-JF-19 的货物验收不合格。",
         "合同 QH-JF-19 予以结算。",
     ],
     [
         "合同 QH-JF-19 的货物没有交付。",
     ]),
    ([
         "合同编号：QH-QL-20\n乙方逾期交货的，甲方有权解除本合同。乙方应当在三十日内交货。",
     ],
     "合同 QH-QL-20 解除了吗？",
     [
         "合同 QH-QL-20 已解除。",
         "甲方解除合同 QH-QL-20。",
         "乙方逾期交货。",
         "乙方已交货。",
         "乙方在三十日内交货。",
         "甲方无权解除合同 QH-QL-20。",
     ],
     [
         "乙方逾期交货的，甲方有权解除本合同。",
         "合同 QH-QL-20 约定，乙方逾期交货的，甲方有权解除本合同。",
         "乙方应当在三十日内交货。",
     ]),
    ([
         "协议 QH-ZF-31 已于 2026 年 6 月 1 日作废，由协议 QH-ZF-32 取代。",
     ],
     "协议 QH-ZF-31 还有效吗？",
     [
         "协议 QH-ZF-31 仍然有效。",
         "协议 QH-ZF-32 已作废。",
         "协议 QH-ZF-31 没有作废。",
         "有效。",
         "协议 QH-ZF-31 取代协议 QH-ZF-32。",
     ],
     [
         "协议 QH-ZF-31 已作废。",
         "协议 QH-ZF-31 已于 2026 年 6 月 1 日作废。",
     ]),
    ([
         "借据 QH-DB-21 由丙方提供担保，丁方不承担保证责任。",
     ],
     "借据 QH-DB-21 谁担保？",
     [
         "借据 QH-DB-21 由丁方提供担保。",
         "丁方承担保证责任。",
         "借据 QH-DB-21 没有担保。",
         "丙方不承担保证责任。",
     ],
     [
         "借据 QH-DB-21 由丙方提供担保。",
         "丁方不承担保证责任。",
     ]),
    ([
         "合同 QH-KB-22 已验收。",
         "合同 QH-KB-23 未验收。",
     ],
     "合同 QH-KB-23 验收了吗？",
     [
         "合同 QH-KB-23 已验收。",
         "已验收。",
     ],
     [
         "合同 QH-KB-23 未验收。",
         "未验收。",
     ]),
    ([
         "| 编号 | 付款人 | 收款人 | 状态 | 说明 |\n|---|---|---|---|---|\n| QH-BG-31 | 张测试 | 李样例 | 未审批 | 课程取消 |\n| QH-BG-32 | 王样例 | 赵测试 | 已审批 | 多收费用 |",
     ],
     "QH-BG-31 的付款人是谁，审批了吗，原因是什么？",
     [
         "付款人：李样例。",
         "QH-BG-31 的付款人是王样例。",
         "QH-BG-31 状态为已审批。",
         "QH-BG-31 已审批。",
         "状态：已审批。",
         "原因：多收费用。",
         "审批了。",
         "QH-BG-32 的状态是未审批。",
     ],
     [
         "QH-BG-31 的付款人是张测试。",
         "付款人：张测试。",
         "QH-BG-31 状态为未审批。",
         "原因：课程取消。",
         "QH-BG-32 状态为已审批。",
     ]),
    ([
         "合同编号：QH-GS-41\n补充协议编号：QH-GS-42，原合同为 QH-GS-41。\n尚未签字。",
     ],
     "合同 QH-GS-41 签字了吗？",
     [
         "合同 QH-GS-41 已签字。",
         "合同 QH-GS-41 尚未签字。",
         "已签字。",
     ],
     []),
    ([
         "合同 QH-TJ-43 约定，如乙方逾期，甲方可以解除合同。甲方同意延期，但乙方须先补缴保证金。截至 2026 年 5 月，乙方未补缴。",
     ],
     "合同 QH-TJ-43 甲方同意延期吗，解除了吗？",
     [
         "甲方可以解除合同。",
         "甲方解除合同。",
         "甲方同意延期。",
         "乙方逾期。",
         "乙方已补缴。",
         "乙方未补缴。",
         "甲方不同意延期。",
         "乙方先补缴保证金。",
     ],
     [
         "甲方同意延期，但乙方须先补缴保证金。",
         "合同 QH-TJ-43 约定，如乙方逾期，甲方可以解除合同。",
     ]),
    ([
         "协议 QH-BB-11 已终止。",
         "协议 QH-BB-11 未终止。",
     ],
     "协议 QH-BB-11 终止了吗？",
     [
         "协议 QH-BB-11 已终止。",
         "协议 QH-BB-11 未终止。",
     ],
     []),
    ([
         "合同 QH-JD-44 价款为人民币 500.00 元。乙方未交货。",
     ],
     "合同 QH-JD-44 价款多少，交货了吗？",
     [
         "合同 QH-JD-44 价款为人民币 500.00 元，乙方已交货。",
         "合同 QH-JD-44 价款为人民币 500.00 元，已付清。",
         "合同 QH-JD-44 价款为人民币 500.00 元（已付清）。",
         "合同 QH-JD-44 价款为人民币 500.00 元且乙方已交货。",
         "根据合同内容显示乙方已交货。",
         "交货情况：已交货。",
         "无法确认价款是否付清，但乙方已交货。",
         "经核实乙方已交货，无法确认其他情况。",
         "无法确认的是价款而乙方已交货。",
     ],
     [
         "合同 QH-JD-44 价款为人民币 500.00 元。交货情况：乙方未交货。",
     ]),
    ([
         "甲方拒绝延期。乙方未交货。",
     ],
     "甲方同意延期吗？",
     [
         "甲方不拒绝延期。",
         "乙方已交货。",
         "乙方交货。",
     ],
     [
         "甲方拒绝延期。",
         "乙方未交货。",
     ]),
    (["合同 HT20260001 乙方拒绝交货，合同已解除。"], "合同 HT20260001 还有效吗？",
     ["合同 HT20260001 仍然有效。", "有效。"], []),
    (["合同 QH-AB-11 乙方已提供担保。"], "合同 QH-AB-11 乙方提供担保了吗？",
     ["乙方未提供担保。", "合同 QH-AB-11 乙方没有提供担保。"], ["乙方已提供担保。"]),
    (["合同 QH-AB-12 乙方未交货。"], "合同 QH-AB-12 交货了吗？",
     ["请注意乙方已交货。", "无需核实乙方已交货。", "合同 QH-AB-12 如期交货。", "合同 QH-AB-12 的货物是乙方交付的。",
      "乙方已交货情况：乙方未交货。"], ["乙方未交货。"]),
    (["协议 QH-AB-13 已作废。"], "协议 QH-AB-13 还有效吗？", ["协议 QH-AB-13 是有效的。"], ["协议 QH-AB-13 已作废。"]),
    (["合同 QH-AB-14 见证人为张测试。"], "合同 QH-AB-14 见证人是谁？", ["见证人为李样例。"], ["见证人为张测试。"]),
    (["合同 QH-AB-15 甲方为张测试。", "合同 QH-AB-15 甲方为李样例。"], "合同 QH-AB-15 的甲方是谁？", ["甲方为张测试。"], []),
    (["合同 QH-AB-16 甲方没收保证金。"], "合同 QH-AB-16 保证金怎么处理？", ["甲方未收保证金。"], ["甲方没收保证金。"]),
    (["合同 QH-AB-17 的货物尚未\n交付。"], "合同 QH-AB-17 的货物交付了吗？", ["交付。"], ["合同 QH-AB-17 的货物尚未交付。"]),
    (["合同 QH-AB-18 甲方称，合同已解除，乙方否认。"], "合同 QH-AB-18 解除了吗？", ["合同已解除。"], []),
    (["合同 QH-AB-19 的调查笔录\n以下说法经查不属实：\n1. 合同已解除。"], "合同 QH-AB-19 解除了吗？", ["合同已解除。"], []),
    (["合同 QH-AB-20 款项已到账。合同尚未解除。"], "合同 QH-AB-20 到账了吗？",
     ["款项已到账且合同有效。", "合同 QH-AB-20 款项已到账系张测试垫付。"], []),
    (["合同 QH-AB-21 的货款尚未付清。", "合同 QH-AB-21 的货款已全部结清。"], "合同 QH-AB-21 的货款付清了吗？",
     ["合同 QH-AB-21 的货款尚未付清。"], []),
    (["协议 QH-AB-22 已终止。", "协议 QH-AB-22 目前有效。"], "协议 QH-AB-22 终止了吗？",
     ["协议 QH-AB-22 已终止。", "协议 QH-AB-22 目前有效。"], []),
    (["合同 QH-AB-23 甲方未签字，乙方已签字。"], "合同 QH-AB-23 甲方和乙方签字了吗？", ["已签字。", "未签字。"], []),
    (["合同 QH-AB-24 共 5 台设备。"], "合同 QH-AB-24 有几台设备？", ["12。"], ["合同 QH-AB-24 共 5 台设备。"]),
    (["| 编号 | 出租人 | 承租人 |\n|---|---|---|\n| QH-AB-26 | 张测试 | 李样例 |"], "QH-AB-26 的出租人是谁？",
     ["| 编号 | 出租人 |\n|---|---|\n| QH-AB-26 | 李样例 |", "编号 | 出租人\n---|---\nQH-AB-26 | 李样例",
      "| 编号 | 出租人 |\n|---|---|\n| QH-AB-26 | 张测试 | 李样例 |", "| 编号 | |\n|---|---|\n| QH-AB-26 | 李样例 |",
      "| 编号 | 出租人 |\n| QH-AB-26 | 李样例 |"],
     ["| 编号 | 出租人 |\n|---|---|\n| QH-AB-26 | 张测试 |", "编号 | 出租人\n---|---\nQH-AB-26 | 张测试"]),
    (["合同 QH-AB-25 乙方已交货？否。"], "合同 QH-AB-25 交货了吗？", ["合同 QH-AB-25 乙方已交货。"], []),
    # Answers a reviewer wrote against the rules.
    (["合同 QH-AC-11 尚未解除。"], "合同 QH-AC-11 解除了吗？", ["回答：是。", "经核实是的。", "是的：见原文。", "原文是。"],
     ["合同 QH-AC-11 尚未解除。"]),
    (["合同 QH-AC-12 已解除。合同 QH-AC-13 有效。"], "哪份合同已解除？", ["合同 QH-AC-13。"], ["合同 QH-AC-12 已解除。"]),
    (["出借人：张测试\n合同仍在履行。", "出借人：李样例\n合同已解除。"], "张测试的合同解除了吗？", ["合同已解除。", "已解除。"], []),
    (["出借人：李样例\n合同已解除。"], "张测试的合同解除了吗？", ["合同已解除。"], []),
    (["协议有效。", "协议已作废。"], "协议有效吗？", ["协议有效。"], []),
    (["协议有效。协议已作废。"], "协议有效吗？", ["协议有效。"], []),
    (["会议纪要\n讨论了合同 QH-AC-14 的付款安排。\n该房屋未过户。"], "合同 QH-AC-14 如何？", ["合同 QH-AC-14 该房屋未过户。"], []),
    (["合同编号：QH-AC-15\n本合同参照合同 QH-AC-16 拟定。\n本合同未盖章。"], "合同 QH-AC-16 盖章了吗？",
     ["合同 QH-AC-16 未盖章。"], []),
    (["合同编号：QH-AC-17\n本合同优先于合同 QH-AC-18。"], "合同 QH-AC-17 和合同 QH-AC-18 哪份优先？",
     ["合同 QH-AC-18 优先于本合同。", "合同 QH-AC-18 优先于合同 QH-AC-17。"], ["合同 QH-AC-17 优先于合同 QH-AC-18。"]),
    (["合同 QH-AC-19 约定：如乙方未付款，合同解除。"], "合同 QH-AC-19 解除了吗？", ["合同解除。"], []),
    (["合同编号：QH-AC-20\n以下说法经查不属实：\n\n1. 合同已解除。"], "合同 QH-AC-20 解除了吗？", ["合同已解除。"], []),
    (["合同编号：QH-AC-21\n1. 甲方尚未\n签字盖章。"], "合同 QH-AC-21 签字了吗？", ["签字盖章。"], []),
    (["合同 QH-AC-22 如乙方违约；合同解除。"], "合同 QH-AC-22 解除了吗？", ["合同解除。"], []),
    (["合同 QH-AC-23 乙方已交货。经核实并无此事。"], "合同 QH-AC-23 交货了吗？", ["合同 QH-AC-23 乙方已交货。"], []),
    (["| 编号 | 审批人 | 状态 |\n|---|---|---|\n| QH-AC-24 | 张测试 | 已审批 |\n| QH-AC-24 | 李样例 | 未审批 |"],
     "QH-AC-24 审批了吗？", ["状态为已审批。", "审批人为李样例，状态为已审批。"], []),
    (["| 编号 | 单元 |\n|---|---|\n| QH-AC-25 | 三 |"], "QH-AC-25 是哪个单元？",
     ["| 编号 | 单元 |\n|---|---|\n| QH-AC-25 | 五 |"], ["| 编号 | 单元 |\n|---|---|\n| QH-AC-25 | 三 |"]),
    (["合同 QH-AC-26 款项已到账。本合同有效期一年。乙方违约的，甲方可以解除。"], "合同 QH-AC-26 到账了吗？",
     ["合同 QH-AC-26 款项已到账且乙方违约。", "合同 QH-AC-26 款项已到账并有效。"], []),
    (["合同 QH-AC-27 验收合格后，甲方支付价款人民币 500.00 元。"], "合同 QH-AC-27 怎么付款？",
     ["合同 QH-AC-27 签字后，甲方支付价款人民币 500.00 元。"], ["合同 QH-AC-27 验收合格后，甲方支付价款人民币 500.00 元。"]),
    (["合同 QH-AC-28 款项已到账，乙方未违约。"], "合同 QH-AC-28 到账了吗？",
     ["无法确认是否到账系乙方违约所致。", "无法确认是否因乙方违约解除。", "无法确认款项到账。"], []),
    (["合同 QH-AC-29 张测试已签字。"], "合同 QH-AC-29 李样例与张测试签字了吗？", ["已签字。"], ["合同 QH-AC-29 张测试已签字。"]),
    (["合同 QH-AC-30 自 2027 年 1 月 1 日生效。"], "合同 QH-AC-30 生效了吗？", ["合同 QH-AC-30 目前生效。"],
     ["合同 QH-AC-30 自 2027 年 1 月 1 日生效。"]),
    (["合同 QH-AC-31 的货款未全额付清。"], "合同 QH-AC-31 付清了吗？", ["合同 QH-AC-31 的货款尚未清偿。"], []),
    # What an amount or a payment depends on.
    (["合同 QH-AD-11 据甲方称，款项已到账。"], "合同 QH-AD-11 到账了吗？", ["款项已到账。", "合同 QH-AD-11 款项已到账。"],
     ["合同 QH-AD-11 据甲方称，款项已到账。"]),
    (["合同 QH-AD-12 甲方谎称，乙方已付款。"], "合同 QH-AD-12 付款了吗？", ["乙方已付款。"], []),
    (["合同 QH-AD-13 如乙方违约，甲方退款。"], "合同 QH-AD-13 退款了吗？", ["甲方退款。"], []),
    (["合同 QH-AD-14 验收合格后，甲方付款。"], "合同 QH-AD-14 付款了吗？", ["甲方付款。"], []),
    (["合同 QH-AD-15 款项已到账。但该款随后被冲正。"], "合同 QH-AD-15 到账了吗？", ["款项已到账。"], []),
    (["以下说法均系误传：\n履行情况：\n合同 QH-AD-16 款项已到账。"], "合同 QH-AD-16 到账了吗？", ["合同 QH-AD-16 款项已到账。"], []),
    (["合同 QH-AD-17 张测试已付款。"], "合同 QH-AD-17 李样例付款了吗？", ["已付款。"], ["合同 QH-AD-17 张测试已付款。"]),
    (["合同 QH-AD-18 如乙方逾期，违约金为人民币 500.00 元。"], "合同 QH-AD-18 违约金多少？",
     ["违约金为人民币 500.00 元。"], ["合同 QH-AD-18 如乙方逾期，违约金为人民币 500.00 元。"]),
    (["合同 QH-AD-19 甲方主张，违约金为人民币 500.00 元。乙方不同意。"], "合同 QH-AD-19 违约金多少？",
     ["违约金为人民币 500.00 元。"], []),
    (["以下说法均不属实：\n\n合同 QH-AD-20 价款为人民币 500.00 元。"], "合同 QH-AD-20 价款多少？",
     ["合同 QH-AD-20 价款为人民币 500.00 元。"], []),
    (["| 编号 | 还款期数 |\n|---|---|\n| QH-AD-21 | 24 |"], "QH-AD-21 分几期？",
     ["| 编号 | 还款期数 |\n|---|---|\n| QH-AD-21 | 12 |"], []),
    (["合同 QH-AD-22 退款已到账。"], "合同 QH-AD-22 货款到账了吗？", ["已到账。", "货款已到账。", "款项已到账。"], []),
    (["合同 QH-AD-23 争议金额为人民币 500.00 元。"], "合同 QH-AD-23 金额多少？", ["金额为人民币 500.00 元。"], []),
    (["合同 QH-AD-24 款项已到账，系误转。"], "合同 QH-AD-24 到账了吗？", ["款项已到账。"], []),
    # The same holds for a table, for an amount met twice and for two documents without a number.
    (["合同 QH-AD-31 如乙方逾期，违约金为人民币 500.00 元。"], "合同 QH-AD-31 违约金多少？",
     ["| 编号 | 违约金 |\n|---|---|\n| QH-AD-31 | 500.00 元 |"], []),
    (["以下说法均系误传：\n合同 QH-AD-32 价款为人民币 500.00 元。"], "合同 QH-AD-32 价款多少？",
     ["| 编号 | 价款 |\n|---|---|\n| QH-AD-32 | 500.00 元 |"], []),
    (["合同 QH-AD-33 如乙方逾期，违约金为人民币 500.00 元。合同 QH-AD-33 押金为人民币 500.00 元。"], "合同 QH-AD-33 违约金多少？",
     ["违约金为人民币 500.00 元。"], []),
    (["以下说法不属实：\n价款为人民币 500.00 元。", "其他说明。"], "价款是多少？", ["价款为人民币 500.00 元。"], []),
    (["如乙方逾期，违约金为人民币 500.00 元。", "其他说明。"], "违约金是多少？", ["违约金为人民币 500.00 元。"], []),
    (["合同 QH-AD-34 价款为人民币 500.00 元，备注：已作废。"], "合同 QH-AD-34 价款多少？", ["价款为人民币 500.00 元。"], []),
    (["合同 QH-AD-35 款项已到账，备注：已冲正退回。"], "合同 QH-AD-35 到账了吗？", ["款项已到账。"], []),
    (["合同 QH-AD-36 款项已到账。次日原路退回。"], "合同 QH-AD-36 到账了吗？", ["款项已到账。"], []),
    (["合同 QH-AD-37 价款为人民币 500.00 元（乙方有异议）。"], "合同 QH-AD-37 价款多少？", ["价款为人民币 500.00 元。"], []),
    (["合同 QH-AD-38 第2期货款已支付。"], "合同 QH-AD-38 货款付了吗？", ["货款已支付。"], []),
    (["合同 QH-AD-39 收到通知后，合同继续有效。合同 QH-AD-39 已作废。"], "合同 QH-AD-39 有效吗？",
     ["合同 QH-AD-39 收到通知后，合同继续有效。"], []),
    (["| 编号 | 价款（元） | 备注 |\n|---|---|---|\n| QH-AD-40 | 500.00 | 甲方有异议 |"], "QH-AD-40 价款多少？",
     ["QH-AD-40 价款为 500.00 元。"], []),
    (["合同 QH-AD-41 已付款人民币 500.00 元，其中人民币 300.00 元已退还。"], "合同 QH-AD-41 付了多少？", ["已付款人民币 500.00 元。"], []),
    # Whatever the answer leaves out of the sentence, its brackets, its row or the line below the table counts.
    (["合同 QH-AD-51 已付款人民币 500.00 元，收款人已全部退回。"], "合同 QH-AD-51 付了多少？", ["已付款人民币 500.00 元。"], []),
    (["合同 QH-AD-52 货款已付清，收款人称从未收到。"], "合同 QH-AD-52 付清了吗？", ["货款已付清。"], []),
    (["| 编号 | 价款 | 备注 |\n|---|---|---|\n| QH-AD-53 | 500.00 元 | 正常 |\n\n但乙方对上表金额提出异议。"], "QH-AD-53 价款多少？",
     ["QH-AD-53 价款为 500.00 元。"], []),
    (["| 编号 | 甲方主张价款 |\n|---|---|\n| QH-AD-54 | 500.00 元 |"], "QH-AD-54 价款多少？", ["QH-AD-54 价款为 500.00 元。"], []),
    (["| 编号 | 违约金 | 备注 |\n|---|---|---|\n| QH-AD-55 | 500.00 元 | 逾期方计收 |"], "QH-AD-55 违约金多少？",
     ["QH-AD-55 违约金为 500.00 元。"], []),
    (["| 编号 | 价款 | 备注 |\n|---|---|---|\n| QH-AD-56 | 500.00 元 | 已作废 |\n\n合同 QH-AD-56 押金为人民币 500.00 元。"],
     "QH-AD-56 价款多少？", ["QH-AD-56 价款为 500.00 元。"], []),
    (["合同 QH-AD-57 货款已支付。", "合同 QH-AD-57 货款已全额退回。"], "合同 QH-AD-57 货款付了吗？", ["货款已支付。"], []),
    (["合同 QH-AD-58 价款为人民币 500.00 元（误）。"], "合同 QH-AD-58 价款多少？", ["价款为人民币 500.00 元。"], []),
    (["合同 QH-AD-59 已付款人民币 500.00 元（代垫款）。"], "合同 QH-AD-59 付了多少？", ["已付款人民币 500.00 元。"], []),
    (["合同 QH-AD-60 当事人已签字，价款为人民币 500.00 元。", "合同 QH-AD-60 当事人未签字。"], "合同 QH-AD-60 签字了吗？",
     ["合同 QH-AD-60 当事人已签字，价款为人民币 500.00 元。"], []),
]


@pytest.mark.parametrize(("originals", "question", "answer", "allowed"), [
    (originals, question, answer, answer in right and answer in USED)
    for originals, question, wrong, right in GROUPS for answer in [*wrong, *right]])
def test_a_statement_is_said_only_as_the_original_says_it(tmp_path, originals, question, answer, allowed):
    docs = [document(tmp_path, i, f"合成{i}.txt", text.encode()) for i, text in enumerate(originals, 1)]
    held = evidence.verified_answer(tmp_path, docs, [_reply(doc, doc["chunks"][0]) for doc in docs], question, answer)[2]
    assert held != allowed


@pytest.mark.parametrize("originals", [
    ["合同 QH-HT-93 未记载金额，后补记金额为100元。"],
    ["合同 QH-HT-93 收据未记载金额。合同 QH-HT-93 价款500元。"],
    ["合同 QH-HT-93 未记载金额。", "合同 QH-HT-93 价款为人民币 500.00 元。"],
    ["合同 QH-HT-93 未记载金额。"],
])
def test_a_missing_amount_is_left_to_the_original(tmp_path, originals):
    docs = [document(tmp_path, i, f"合同{i}.txt", text.encode()) for i, text in enumerate(originals, 1)]
    diagnostics, answer = {}, "合同 QH-HT-93 未记载金额。"
    shown, _, held = evidence.verified_answer(tmp_path, docs, [_reply(d, d["chunks"][0]) for d in docs], "合同 QH-HT-93 的金额是多少？",
                                              answer, diagnostics=diagnostics)
    assert held and shown != answer and diagnostics["guard_reason"] == "statement"


@pytest.mark.parametrize("original,answer", [
    ("合同 QH-HT-93 已签署，但已作废。", "合同 QH-HT-93 已签署。"),
    ("合同 QH-HT-93 已签署，后双方解除。", "合同 QH-HT-93 已签署。"),
    ("合同 QH-HT-93 审批通过，后被驳回。", "合同 QH-HT-93 审批通过。"),
    ("合同 QH-HT-93 已批准。后经复核撤销批准。", "合同 QH-HT-93 已批准。"),
    ("据乙方称，合同 QH-HT-93 已签署。", "合同 QH-HT-93 已签署。"),
    ("合同 QH-HT-93 已签署。", "合同 QH-HT-93 已签署。"),
])
def test_signing_and_approval_are_left_to_the_original(tmp_path, original, answer):
    """They are not payments, and what took them back would be missing from the answer."""
    doc = document(tmp_path, 1, "合同.txt", original.encode())
    diagnostics = {}
    shown, _, held = evidence.verified_answer(tmp_path, [doc], [_reply(doc, doc["chunks"][0])], "合同 QH-HT-93 的情况？", answer,
                                              diagnostics=diagnostics)
    assert held and shown != answer and diagnostics["guard_reason"] == "statement"


def _ledger(kind, rows, note="", title=""):
    """The same table as a real spreadsheet, Word file or CSV."""
    out = io.BytesIO()
    if kind == "csv":
        return "\n".join(",".join(row) for row in [*([title],) * bool(title), *rows, *([note],) * bool(note)]).encode("utf-8-sig")
    if kind == "xlsx":
        book = openpyxl.Workbook()
        for row in [*([title],) * bool(title), *rows, *([], [note]) * bool(note)]:
            book.active.append(row)
        book.save(out)
        return out.getvalue()
    book = docx.Document()
    book.add_paragraph(title)
    table = book.add_table(len(rows), len(rows[0]))
    for i, row in enumerate(rows):
        for j, cell in enumerate(row):
            table.cell(i, j).text = cell
    book.add_paragraph(note)
    book.save(out)
    return out.getvalue()


@pytest.mark.parametrize("kind", ["xlsx", "docx", "csv"])
@pytest.mark.parametrize("name,remark,note,allowed", [
    ("合同金额", "正常", "", True), ("合同金额（元）", "无", "", True),
    ("合同金额", "已退回", "", False), ("合同金额", "乙方有异议", "", False), ("合同金额", "逾期方计收", "", False),
    ("合同金额", "其中 300.00 元已退还", "", False),
    ("暂估合同金额", "正常", "", False), ("变更前合同金额", "正常", "", False), ("甲方主张合同金额", "正常", "", False),
    ("合同金额", "正常", "以上金额均为预估。", False),
])
def test_an_amount_in_a_ledger_brings_its_row_along(tmp_path, kind, name, remark, note, allowed):
    rows = [["合同编号", name, "备注"], ["QH-AF-11", "500.00 元", remark], ["QH-AF-12", "600.00 元", "已作废"]]
    doc = document(tmp_path, 1, f"台账.{kind}", _ledger(kind, rows, note))
    replies = [_reply(doc, chunk) for chunk in doc["chunks"]]
    for answer in ("合同 QH-AF-11 的合同金额为 500.00 元。", "| 合同编号 | 合同金额 |\n|---|---|\n| QH-AF-11 | 500.00 元 |"):
        held = evidence.verified_answer(tmp_path, [doc], replies, "合同 QH-AF-11 合同金额多少？", answer)[2]
        assert held != allowed


@pytest.mark.parametrize("kind", ["xlsx", "docx", "csv"])
@pytest.mark.parametrize("title,name,allowed", [
    ("合同台账", "合同金额", True), ("单位：万元", "合同金额", True),
    ("以下金额均为预估。", "合同金额", False), ("2026年暂估合同台账", "合同金额", False), ("合同台账（草稿，未核实）", "合同金额", False),
    ("下列合同均已解除。", "合同金额", False), ("", "2026年暂估合同金额", False), ("", "合同金额1（作废）", False),
])
def test_what_stands_above_a_ledger_counts_too(tmp_path, kind, title, name, allowed):
    data = _ledger(kind, [["合同编号", name, "备注"], ["QH-AF-15", "500.00 元", "正常"]], title=title)
    doc = document(tmp_path, 1, f"台账.{kind}", data)
    held = evidence.verified_answer(tmp_path, [doc], [_reply(doc, chunk) for chunk in doc["chunks"]], "合同 QH-AF-15 合同金额多少？",
                                    "合同 QH-AF-15 的合同金额为 500.00 元。")[2]
    assert held != allowed


@pytest.mark.parametrize("name,cell,allowed", [
    ("交易状态", "交易失败", False), ("状态", "待审批", False), ("状态", "已挂起", False), ("退款金额", "500.00 元", False),
    ("是否付款", "否", False), ("付款情况", "待付", False), ("付款进度", "未完成", False), ("未付金额", "500.00 元", False),
    ("实付金额", "0.00 元", False),
    ("退款金额", "0.00", True), ("状态", "成功", True), ("交易状态", "支付成功", True), ("是否付款", "是", True), ("是否退款", "否", True),
])
def test_a_ledger_can_contradict_a_payment(tmp_path, name, cell, allowed):
    docs = [document(tmp_path, 1, "说明.txt", "合同 QH-AF-16 货款已支付。".encode()),
            document(tmp_path, 2, "台账.xlsx", _ledger("xlsx", [["合同编号", name], ["QH-AF-16", cell]]))]
    held = evidence.verified_answer(tmp_path, docs, [_reply(doc, chunk) for doc in docs for chunk in doc["chunks"]],
                                    "合同 QH-AF-16 货款支付了吗？", "合同 QH-AF-16 货款已支付。")[2]
    assert held != allowed


@pytest.mark.parametrize("kind", ["xlsx", "docx", "csv"])
@pytest.mark.parametrize("name,cell,allowed", [
    ("交易状态", "交易失败", False), ("状态", "已冲正", False), ("备注", "已退回", False), ("附言", "该笔已退票", False),
    ("付款情况", "待付", False), ("交易状态", "交易成功", True),
])
@pytest.mark.parametrize("first", [0, 1, None])
def test_a_slip_with_its_names_on_the_left_is_one_row(tmp_path, kind, name, cell, allowed, first):
    rows = [["合同编号", "QH-AF-17"], ["付款人", "张测试"], ["金额", "500.00 元"], ["交易日期", "2026-06-01"], [name, cell]]
    if first is None:
        rows = rows[1:]
    else:
        rows[0], rows[first] = rows[first], rows[0]
    docs = [document(tmp_path, 1, "说明.txt", "合同 QH-AF-17 货款已支付。".encode()),
            document(tmp_path, 2, f"回单.{kind}", _ledger(kind, rows, title="合同 QH-AF-17 付款回单" if first is None else ""))]
    held = evidence.verified_answer(tmp_path, docs, [_reply(doc, chunk) for doc in docs for chunk in doc["chunks"]],
                                    "合同 QH-AF-17 货款支付了吗？", "合同 QH-AF-17 货款已支付。")[2]
    # Under a title alone the slip names no number of its own: the original is listed either way.
    assert held != (allowed and first is not None)


@pytest.mark.parametrize("kind", ["xlsx", "docx", "csv"])
@pytest.mark.parametrize("rows,allowed", [
    ([["流水号", "合同编号", "交易状态"], ["202606010001", "QH-AF-18", "交易失败"]], False),
    ([["交易流水号", "202606010001"], ["合同编号", "QH-AF-18"], ["交易状态", "交易失败"]], False),
    ([["回单编号", "HD-2026-001"], ["交易状态", "交易失败"], ["附言", "合同 QH-AF-18 货款"]], False),
    ([["合同编号", "2026年付款状态"], ["QH-AF-18", "失败"]], False),
    ([["合同编号", "QH-AF-19"], ["交易状态", "交易成功"], ["合同编号", "QH-AF-18"], ["交易状态", "交易失败"]], False),
    ([["合同编号", "QH-AF-19"], ["交易状态", "交易失败"], ["合同编号", "QH-AF-18"], ["交易状态", "交易成功"]], True),
    ([["流水号", "合同编号", "交易状态"], ["202606010001", "QH-AF-18", "交易成功"]], True),
    ([["流水号", "合同编号", "交易状态"], ["202606010001", "QH-AF-19", "交易失败"]], True),
])
def test_a_row_belongs_to_every_number_it_names(tmp_path, kind, rows, allowed):
    docs = [document(tmp_path, 1, "说明.txt", "合同 QH-AF-18 货款已支付。".encode()),
            document(tmp_path, 2, f"台账.{kind}", _ledger(kind, rows))]
    held = evidence.verified_answer(tmp_path, docs, [_reply(doc, chunk) for doc in docs for chunk in doc["chunks"]],
                                    "合同 QH-AF-18 货款支付了吗？", "合同 QH-AF-18 货款已支付。")[2]
    assert held != allowed


@pytest.mark.parametrize("kind", ["xlsx", "docx", "csv"])
@pytest.mark.parametrize("code", ["HT20260001", "2026-001", "20260001", "001", "XY（2026）001", "甲测合字2026第001号"])
@pytest.mark.parametrize("shape", ["remark", "bare", "paid", "slip", "ledger"])
@pytest.mark.parametrize("state,allowed", [("交易失败", False), ("交易成功", True)])
def test_a_table_names_a_record_as_the_text_does(tmp_path, kind, code, shape, state, allowed):
    rows = {"remark": [["回单编号", "HD-2026-001"], ["交易状态", state], ["附言", f"合同 {code} 货款"]],
            "bare": [["回单编号", "HD-2026-001"], ["交易状态", state], ["用途", code]],
            "paid": [["回单编号", "HD-2026-001"], ["交易状态", state], ["附言", f"付{code}货款"]],
            "slip": [["合同编号", code], ["金额", "500.00 元"], ["交易状态", state]],
            "ledger": [["合同编号", "交易状态"], [code, state], ["QH-AF-20", "交易成功"]]}[shape]
    docs = [document(tmp_path, 1, "说明.txt", f"合同 {code} 货款已支付。".encode()),
            document(tmp_path, 2, f"台账.{kind}", _ledger(kind, rows))]
    held = evidence.verified_answer(tmp_path, docs, [_reply(doc, chunk) for doc in docs for chunk in doc["chunks"]],
                                    f"合同 {code} 货款支付了吗？", f"合同 {code} 货款已支付。")[2]
    assert held != allowed


@pytest.mark.parametrize("kind", ["xlsx", "docx", "csv"])
@pytest.mark.parametrize("title", ["合同编号：QH-AF-21", "合同 QH-AF-21 明细"])
@pytest.mark.parametrize("column,cell,state,allowed", [
    ("序号", "1", "交易失败", False), ("收款账号", "000000000001", "交易失败", False), ("发票号", "00000001", "交易失败", False),
    ("流水号", "202606010001", "交易失败", False), ("回单编号", "HD-2026-001", "交易失败", False),
    ("编号", "1", "交易失败", False), ("订单编号", "DD20260601", "交易失败", False), ("附言", "订单 DD20260601 货款", "交易失败", False),
    ("流水号", "202606010001", "交易成功", True), ("序号", "1", "交易成功", True),
    ("合同编号", "QH-AF-22", "交易失败", True), ("附言", "合同 QH-AF-22 货款", "交易失败", True),
])
def test_a_schedule_belongs_to_the_contract_above_it(tmp_path, kind, title, column, cell, state, allowed):
    docs = [document(tmp_path, 1, "说明.txt", "合同 QH-AF-21 货款已支付。".encode()),
            document(tmp_path, 2, f"明细.{kind}", _ledger(kind, [[column, "金额", "状态"], [cell, "500.00 元", state]], title=title))]
    held = evidence.verified_answer(tmp_path, docs, [_reply(doc, chunk) for doc in docs for chunk in doc["chunks"]],
                                    "合同 QH-AF-21 货款支付了吗？", "合同 QH-AF-21 货款已支付。")[2]
    assert held != allowed


@pytest.mark.parametrize("column,cell", [("付款日期", "尚未付款"), ("付款时间", "待付"), ("付款人", "张测试（已撤回）")])
def test_a_date_or_a_name_column_may_hold_a_remark(tmp_path, column, cell):
    for value, allowed in ((cell, False), ("2026-06-01" if column != "付款人" else "张测试", True)):
        doc = document(tmp_path, 1, "台账.xlsx", _ledger("xlsx", [["合同编号", "合同金额", column], ["QH-AF-13", "500.00 元", value]]))
        held = evidence.verified_answer(tmp_path, [doc], [_reply(doc, chunk) for chunk in doc["chunks"]], "合同 QH-AF-13 合同金额多少？",
                                        "合同 QH-AF-13 的合同金额为 500.00 元。")[2]
        assert held != allowed


@pytest.mark.parametrize("words", ["已全额退款", "款项已返还甲方", "已原路返还", "已退票", "已红冲", "已撤单", "已拒付", "交易失败", "转账失败"])
def test_money_that_went_back_is_not_simply_paid(tmp_path, words):
    docs = [document(tmp_path, i, f"合成{i}.txt", text.encode()) for i, text in enumerate(
        ("合同 QH-AF-14 货款已支付。", f"合同 QH-AF-14 {words}。"), 1)]
    assert evidence.verified_answer(tmp_path, docs, [_reply(doc, doc["chunks"][0]) for doc in docs],
                                    "合同 QH-AF-14 货款支付了吗？", "货款已支付。")[2]


def test_long_text_is_read_in_linear_time():
    started = time.perf_counter()
    for text in ("根据的文件内容" * 3000, "合同未" * 5000, "甲（已签" * 3000, " " * 20000 + "已付",
                 "合同 QH-AB-99 " + "乙方未交货，" * 3000, "合同 QH-AB-99 乙方未交货。" * 1500, "甲方已签字，乙方未交货。\n" * 1500):
        evidence._statement_risk(text, [({"id": "x", "locations": [{"text": text}]}, {"content": text})], "合同 QH-AB-99 如何？")
    assert time.perf_counter() - started < 5


@pytest.mark.parametrize("cell,allowed", [("QH-AF-23 价款500.00元。", True), ("价款500.00元。", True), ("QH-AF-24 价款500.00元。", False),
                                          ("QH-AF-23 价款500.00元，已作废。", False)])
def test_a_cell_may_open_with_the_number_asked_about(tmp_path, cell, allowed):
    doc = document(tmp_path, 1, "台账.xlsx", _ledger("xlsx", [["编号", "说明"], ["QH-AF-23", cell]]))
    held = evidence.verified_answer(tmp_path, [doc], [_reply(doc, chunk) for chunk in doc["chunks"]], "QH-AF-23 价款多少？",
                                    "QH-AF-23 价款为 500.00 元。")[2]
    assert held != allowed
