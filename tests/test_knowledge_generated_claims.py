"""Generated descriptions and return terms checked against synthetic originals."""
import re

import pytest

from app.services.knowledge import engine, library, lookup, paths, review
from knowledge_fixtures import document
from test_knowledge_citation_binding import verify
from test_knowledge_reference_scope import summary
from test_knowledge_service import bind, kb
from test_knowledge_wiki_edit import HEAD, change, desk, post, publish, row


AGREEMENT = "商店甲与公司乙在合同 KB-001 中约定退货办法。"
TERM = "甲收到退回设备后向乙退还预付款 120.50 元。"
SOURCE = AGREEMENT + TERM + "退款不属于投资收益。"
REPLY = "合同 KB-001，" + TERM
QUESTION = "合同 KB-001 的退货办法是什么？"


def test_classifier_is_not_an_amount_or_permission_to_add_other_claims(tmp_path):
    doc = document(tmp_path, 1, "寄存.txt", "仓库登记设备的寄存手续。领取人应交回寄存卡。".encode())
    text = "**仓库登记**：一种用于管理设备寄存与领取的登记流程。"
    chunks = [(doc, doc["chunks"][0])]
    # The answer rewords the original, so it lists the original instead. A page keeps its own rules.
    verify(tmp_path, [doc], chunks, "", text, answer_ok=False, page_ok=True)
    for extra in ("登记一元。", "申请金额一。", "申请人民币一元。", "申请金额一百元。", "已到账。"):
        verify(tmp_path, [doc], chunks, "", text + extra, answer_ok=False, page_ok=False)
    page, = review.project(summary([doc], text + "必须现场办理。"), tmp_path, workspace=True)["pages"]
    assert page["risk"] == "qualification" and page["pending"] and not page.get("editable")


@pytest.mark.parametrize("text", [
    SOURCE,
    AGREEMENT + "甲在收到退回的设备后，向乙返还预付款人民币120.5元。",
    AGREEMENT + "甲收到退回设备后应向乙退还120.50元预付款。",
    "合同 KB-001 约定：收到退回设备后，甲应向乙退还预付款 **120.50 元**。",
    "合同 KB-001，甲收到退回设备后向乙退还预付款壹佰贰拾元伍角。",
])
def test_conditional_refund_keeps_both_parties_and_the_record(tmp_path, text):
    doc = document(tmp_path, 1, "退货.md", SOURCE.encode())
    # An arrangement, or a condition in other words, is not used in an answer. The original is listed instead.
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], QUESTION, text, answer_ok=not re.search("设备后，|约定", text),
           page_ok=True)


@pytest.mark.parametrize("wrong", [
    "甲收到退回设备后向丙退还预付款120.50元。",
    "丙收到退回设备后向乙退还预付款120.50元。",
    "乙收到退回设备后向甲退还预付款120.50元。",
    "甲收到退回设备后向乙退还预付款120.05元。",
    "甲收到退回设备后向乙退还预付款120.50美元。",
    "甲收到退回设备前向乙退还预付款120.50元。",
    "甲收到退回设备后向乙退还保证金120.50元。",
    "甲向乙退还预付款120.50元。",
    "甲收到退回设备后已向乙退还预付款120.50元。",
    "甲收到退回设备后向乙退还了预付款120.50元。",
    "甲已向乙支付120.50元。", "乙已到账120.50元。",
    TERM + "甲已履行退款义务。", TERM + "乙已收取退款。",
    TERM + "乙已收到预付款。", TERM + "甲已支付。", TERM + "款项已到账。",
    TERM + "乙收取了退款。", TERM + "甲已全额退款。", TERM + "乙实际收到退款。",
    TERM + "甲支付了款项。", TERM + "乙已收到退还的预付款。", TERM + "甲尚未退还预付款。",
    TERM + "退款属于投资收益。",
    TERM + "收款方为丙。", TERM + "丙是收款人。", TERM + "另有退款80元。",
    TERM + "乙收到退款。", TERM + "返还款已转账。", TERM + "丙收取了预付款。",
])
def test_terms_never_certify_performance_or_a_changed_payment(tmp_path, wrong):
    doc = document(tmp_path, 1, "退货.md", SOURCE.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], QUESTION, AGREEMENT + wrong,
           answer_ok=False, page_ok=False)


@pytest.mark.parametrize("source", [
    AGREEMENT + "\n" + TERM, AGREEMENT + "另有约定。" + TERM,
    "合同 KB-001 和合同 KB-002 中约定退货办法。" + TERM,
    "合同 KB-001 未约定退货办法。" + TERM,
    AGREEMENT + TERM.replace("乙", "丙"), AGREEMENT + TERM.replace("元", "美元"),
    SOURCE + AGREEMENT + TERM.replace("120.50", "900"),
])
def test_only_an_adjacent_unambiguous_return_clause_can_supply_the_amount(tmp_path, source):
    doc = document(tmp_path, 1, "退货.md", source.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], QUESTION, SOURCE, answer_ok=False, page_ok=False)


def test_question_limits_a_verified_page_to_the_requested_contract(tmp_path):
    other = SOURCE.replace("KB-001", "KB-002").replace("120.50", "900")
    doc = document(tmp_path, 1, "退货.md", (SOURCE + other).encode())
    chunks = [(doc, doc["chunks"][0])]
    verify(tmp_path, [doc], chunks, QUESTION, SOURCE + other, answer_ok=False, page_ok=True)
    verify(tmp_path, [doc], chunks, "合同 KB-001 和合同 KB-002 的退货办法？", REPLY + REPLY.replace("KB-001", "KB-002").replace("120.50", "900"),
           answer_ok=True, page_ok=True)
    verify(tmp_path, [doc], chunks, QUESTION, REPLY.replace("120.50", "900"), answer_ok=False, page_ok=False)
    verify(tmp_path, [doc], chunks, QUESTION, REPLY.replace("KB-001", "KB-002"), answer_ok=False, page_ok=False)
    verify(tmp_path, [doc], chunks, QUESTION, SOURCE.replace("公司乙", "公司丙"), answer_ok=False, page_ok=False)
    for question in (QUESTION, "KB-001 的情况？", "编号 KB-001 的情况？"):
        for extra in ("另见合同 KB-002。", "KB-002。"):
            verify(tmp_path, [doc], chunks, question, REPLY + extra, answer_ok=False, page_ok=True)
    doc["chunks"][0]["content"] = other
    verify(tmp_path, [doc], chunks, QUESTION, SOURCE, answer_ok=False, page_ok=False)


def test_a_question_cannot_change_the_return_term_or_recipient(tmp_path):
    doc = document(tmp_path, 1, "退货.md", SOURCE.encode())
    for question, ok in [("甲收到退回设备后向乙退还多少预付款？", True),
                         ("甲在收到退回设备后应向乙退还多少预付款？", True),
                         ("甲收到退回设备后向丙退还多少预付款？", False),
                         ("已退款多少？", False), ("乙是否已收到预付款？", False)]:
        verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "合同 KB-001 " + question, REPLY,
               answer_ok=ok, page_ok=True)


@pytest.mark.parametrize("source", ["乙约定签收后办理并收取退款。", "乙已收到预付款。", "乙已收取退款。"])
def test_refund_language_cannot_certify_a_bank_credit(tmp_path, source):
    doc = document(tmp_path, 1, "说明.txt", source.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "", "退款已到账。", answer_ok=False, page_ok=False)


@pytest.mark.parametrize("source,claim", [
    ("合同 KB-001 预付款120.50元。", "合同 KB-001 退还预付款120.50元。"),
    ("合同 KB-001 退还预付款120.50元。", "合同 KB-001 预付款120.50元。"),
    ("合同 KB-001 甲已向乙支付120.50元。", "合同 KB-001 甲已向乙支付预付款120.50元。"),
    (AGREEMENT + TERM, SOURCE),
    (SOURCE.replace("不属于", "属于"), SOURCE),
])
def test_payment_purpose_needs_evidence(tmp_path, source, claim):
    doc = document(tmp_path, 1, "说明.txt", source.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], QUESTION, claim, answer_ok=False, page_ok=False)


def test_an_unsupported_payment_is_visible_even_with_a_detached_description(tmp_path):
    doc = document(tmp_path, 1, "退货.md", SOURCE.encode())
    text = "该笔退款不属于投资收益。\n\n甲已履行退款义务。"
    page, = review.project(summary([doc], text), tmp_path, workspace=True)["pages"]
    assert page["pending"] and page["riskText"] == "已履行退款义务"


@pytest.mark.parametrize("statement,question", [
    ("甲已向乙支付预付款120.50元。", "已支付多少？"),
    ("甲已向乙退还预付款120.50元。", "退还预付款多少？"),
    ("已到账120.50元。", "到账多少？"),
])
def test_evidenced_payments_are_still_readable(tmp_path, statement, question):
    text = "合同 KB-001 " + statement
    doc = document(tmp_path, 1, "说明.txt", text.encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "合同 KB-001 " + question, text,
           answer_ok=True, page_ok=True)


def test_correct_term_can_be_edited_and_restored_but_not_marked_paid(desk):
    client, window, _, view = desk
    root = paths.case_root("7")
    folder = root / HEAD
    doc = document(folder, 3, "说明.txt", SOURCE.encode())
    view["documents"].append(doc)
    view["pages"][-1].update(content=SOURCE, source_refs=[doc["id"]], chunk_refs=[doc["chunks"][0]["id"]])
    for path in ("view.json", "data/native.json"):
        engine.write(folder / path, view)
    current = bind(client, window, request=3).json()
    correct = "合同 KB-001 约定：甲收到退回设备后向乙返还预付款120.50元。"
    saved = publish(client, current, **change(current, correct, "other"))
    pointer = library.state(root)
    for wrong in (correct.replace("乙", "丙"), correct + "退款已到账。"):
        assert post(client, saved, "note", **change(saved, wrong, "other")).status_code == 400
        assert library.state(root) == pointer
    fresh = bind(client, window, request=4).json()
    assert row(fresh, "other")["content"] == correct
    assert lookup.wiki_page("7", "Topic")["content"] == SOURCE
    assert post(client, saved, "note", wiki=True, id="other", version=2, restore=1).status_code == 409
    restored = publish(client, fresh, wiki=True, id="other", version=2, restore=1)
    assert row(restored, "other")["content"] == SOURCE
