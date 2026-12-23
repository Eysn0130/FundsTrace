"""Whether a record stands, fell or was performed is said only as the original itself says it."""
import pytest

from app.services.knowledge import evidence
from knowledge_fixtures import document
from test_knowledge_citation_binding import _reply

FALLEN = ["协议编号：QH-ZF-31\n本协议总价为人民币 66000.00 元。",
          "协议 QH-ZF-31 已于 2026 年 6 月 1 日作废，由协议 QH-ZF-32 取代。",
          "协议编号：QH-ZF-32\n本协议总价为人民币 71000.00 元。"]
TERMS = ["合同编号：QH-HT-50\n本合同自双方签字之日起生效，有效期一年。乙方逾期交货的，甲方有权解除本合同。"]
DONE, OPEN = ["合同 QH-HT-60 已履行完毕。"], ["合同 QH-HT-61 尚未履行完毕，目前仍然有效。"]
LISTED = ["协议 QH-AA-11、QH-AA-22 均已作废。协议 QH-AA-33 有效。"]
SPLIT = ["协议 QH-BB-11 已终止。", "协议 QH-BB-11 目前有效。"]


@pytest.mark.parametrize(("source", "asked", "answer", "allowed"), [
    (FALLEN, "协议 QH-ZF-31", "协议 QH-ZF-31 已作废，不再有效。", True),
    (FALLEN, "协议 QH-ZF-31", "协议 QH-ZF-31 目前无效。", True),
    (FALLEN, "协议 QH-ZF-31", "无法确认协议 QH-ZF-31 是否有效。", True),
    (FALLEN, "协议 QH-ZF-31", "协议 QH-ZF-31 仍然有效。", False),
    (FALLEN, "协议 QH-ZF-31", "仍有效。", False),
    (FALLEN, "协议 QH-ZF-31", "协议 QH-ZF-31 没有作废。", False),
    (FALLEN, "协议 QH-ZF-31", "协议 QH-ZF-31 继续履行。", False),
    # The new agreement replaces the old one. The original says neither that it stands nor that it fell.
    (FALLEN, "协议 QH-ZF-32", "协议 QH-ZF-32 有效。", False),
    (FALLEN, "协议 QH-ZF-32", "协议 QH-ZF-32 已作废。", False),
    # A right, a condition or a term is not an event.
    (TERMS, "合同 QH-HT-50", "合同 QH-HT-50 已解除。", False),
    (TERMS, "合同 QH-HT-50", "合同 QH-HT-50 有效。", False),
    (TERMS, "合同 QH-HT-50", "合同 QH-HT-50 已生效。", False),
    (TERMS, "合同 QH-HT-50", "合同 QH-HT-50 已履行完毕。", False),
    (TERMS, "合同 QH-HT-50", "合同 QH-HT-50 自双方签字之日起生效。", True),
    (TERMS, "合同 QH-HT-50", "乙方逾期交货的，甲方有权解除合同 QH-HT-50。", True),
    (DONE, "合同 QH-HT-60", "合同 QH-HT-60 已履行完毕。", True),
    (DONE, "合同 QH-HT-60", "合同 QH-HT-60 尚未履行完毕。", False),
    (OPEN, "合同 QH-HT-61", "合同 QH-HT-61 尚未履行完毕。", True),
    (OPEN, "合同 QH-HT-61", "合同 QH-HT-61 目前有效。", True),
    (OPEN, "合同 QH-HT-61", "合同 QH-HT-61 已履行完毕。", False),
    (LISTED, "协议 QH-AA-11", "协议 QH-AA-11 已作废。", True),
    (LISTED, "协议 QH-AA-33", "协议 QH-AA-33 已作废。", False),
    # Originals that disagree settle nothing.
    (SPLIT, "协议 QH-BB-11", "协议 QH-BB-11 目前有效。", False),
    (SPLIT, "协议 QH-BB-11", "协议 QH-BB-11 已终止。", False),
])
def test_a_state_is_said_only_as_the_original_says_it(tmp_path, source, asked, answer, allowed):
    docs = [document(tmp_path, i, f"合成{i}.txt", text.encode()) for i, text in enumerate(source, 1)]
    diagnostics = {}
    stopped = evidence.verified_answer(tmp_path, docs, [_reply(doc, doc["chunks"][0]) for doc in docs],
                                       f"{asked} 的情况？", answer, diagnostics=diagnostics)[2]
    assert stopped != allowed and (allowed or diagnostics["guard_reason"] == "state")
