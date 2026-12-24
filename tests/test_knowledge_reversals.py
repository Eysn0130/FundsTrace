"""A page that states "已付清" or "已签署" shows the original's own words where it takes that back. All text is synthetic."""
import pytest
from knowledge_fixtures import document
from test_knowledge_reference_scope import summary

from app.services.knowledge import review
from app.services.knowledge.reversals import left_out

K, PAID, SIGNED = "合同 QH-HT-93", "合同 QH-HT-93 货款已付清。", "合同 QH-HT-93 已签署。"


NOTE = "## 同一份原件另有说明"


def shown(tmp_path, original, text, name="合同.txt", **extra):
    doc = document(tmp_path, 1, name, original.encode())
    view = summary([doc], text)
    view["pages"][0].update(extra)
    return review.project(view, tmp_path)["pages"][0]


@pytest.mark.parametrize("original,text", [
    (f"{K} 已签署，但已作废。", SIGNED), (f"{SIGNED}\n该合同后被解除。", SIGNED), (f"{K} 审批通过，后被驳回。", f"{K} 审批通过。"),
    (f"据乙方称，{SIGNED}", SIGNED), (f"{K} 已支付100元，后全额退回。", f"{K} 已支付100元。"),
    (f"{K} 未记载金额，后补记金额为100元。", f"{K} 未记载金额。"),
    *[(PAID + tail, PAID) for tail in (
        "货款后被退回。", "货款因账号不符被退回。", "货款已退还。", "款项已返还。", "已全额退款。", "乙方已将货款转回甲方账户。", "未能到账已退回。",
        "依约定条款予以解除。", "双方约定解除合同。", "双方依据违约条款解除了合同。", "经查，款项实际未支付。", "乙方否认收到货款。",
        "该笔付款系误付。", "乙方不认可。", "上述说法不属实。", "流水号 20260101123456。货款后被退回。", "按凭证 PZ-001，货款被退回。",
        "合同 QH-HT-94 货款已付清。上述两份合同均已解除。", "合同 QH-HT-94 货款已付清。两笔货款均被退回。",
        "乙方退还货款500元。", "因逾期交货，乙方退回货款。", "退款金额：500.00元", "付款状态：失败", "款项至今未到账。", "乙方负责人已退回货款。",
        "可是货款被退回。", "货款超过十日后被退回。", "款项被自动退回。", "货款及保证金已退回。", "参见合同 QH-HT-94。货款后被退回。",
        "收据编号 SJ-001。货款后被退回。")],
    *[(f"{K} {said}{K} 货款后被退回。", f"{K} {said}") for said in ("甲方支付货款500元。", "乙方收到货款500元。", "货款如期付清。", "申请人已支付货款。")],
    (f"{K} 合同有效。该合同后被解除。", f"{K} 合同有效。"), (f"{SIGNED}本合同作废，以新合同为准。", SIGNED),
    # The page says something like it, but not that.
    (f"{PAID}货款后被退回。", f"{PAID}货款未被退回。"), (f"{PAID}货款后被退回。", f"{PAID}发票已退回。"),
    (f"{PAID}甲方对付款提出异议。", f"{PAID}乙方对质量无异议。"),
    ("| 合同编号 | 状态 | 是否作废 |\n|---|---|---|\n| QH-HT-93 | 已签署 | 是 |", SIGNED),
])
def test_what_took_it_back_stands_beside_the_page(tmp_path, original, text):
    page = shown(tmp_path, original, text)
    assert "risk" not in page and page["content"].startswith(text + "\n\n" + NOTE) and "合同.txt" in page["content"]


@pytest.mark.parametrize("name,value", [("付款状态", "失败"), ("退回日期", "2026-05-03"), ("已退款", "500.00"), ("冲正标志", "已冲正"),
                                        ("是否退款", "有"), ("撤销", "✓"), ("退款金额", "500.00")])
@pytest.mark.parametrize("sheet", [True, False])
def test_a_table_is_read_by_its_columns(tmp_path, name, value, sheet):
    rows = [["合同编号", "付款情况", name], ["QH-HT-93", "已付清", value]]
    text = "\n".join(map(",".join, rows)) if sheet else "\n".join("| " + " | ".join(row) + " |" for row in [rows[0], ["---"] * 3, rows[1]])
    page = shown(tmp_path, text, f"{K} 已付清。", "台账.csv" if sheet else "台账.txt")
    assert NOTE in page["content"] or page["excerpt"] and value in page["content"]
    blank = text.replace(value, "")
    assert NOTE not in shown(tmp_path, blank, f"{K} 已付清。", "台账.csv" if sheet else "台账.txt")["content"]


@pytest.mark.parametrize("original,text", [
    (f"{K} 已签署，但已作废。", f"{K} 已签署，但已作废。"), (f"{PAID}货款后被退回。", f"{PAID}货款后被退回。"),
    (f"{SIGNED}合同 QH-HT-94 已作废。", SIGNED), (f"{K} 已签署，合同 QH-HT-94 已作废。", SIGNED), (f"{K} 未记载金额。", f"{K} 未记载金额。"),
])
def test_a_page_that_tells_it_or_another_record_stays(tmp_path, original, text):
    assert shown(tmp_path, original, text)["content"] == text


@pytest.mark.parametrize("clause", [
    "任何一方违约的，守约方可解除合同。", "乙方逾期交货超过十日，甲方解除合同的，乙方退回全部货款。", "因不可抗力致使合同无法履行，双方协商解除合同。",
    "本合同的变更、解除、终止，双方另行签订书面协议。", "发票开具错误的，乙方负责作废重开。", "复印件无效。", "保证金在验收合格后退回甲方。",
    "质保金待质保期结束后退回乙方。", "甲方对质量有异议，在收货后七日内书面提出。", "收货后七日内未提出异议，视为合格。", "第八条 合同的解除", "八、合同终止",
    "本合同签订后，原协议作废。", "此前双方签订的意向书同时废止。", "该款项不予退回。", "本合同不可撤销。", "未发生退票、退汇情况。", "没有发现退回记录。",
    "该笔付款未被银行退回，状态正常。", "至今未解除。", "是否作废：否", "冲正标志：正常", "退回金额：0.00元", "双方均无任何异议。",
    "| 合同编号 | 是否作废 | 退回金额 |\n|---|---|---|\n| QH-HT-93 | 否 | 0.00 |",
])
def test_an_ordinary_clause_takes_nothing_back(clause):
    assert left_out(PAID + SIGNED, f"合同编号：QH-HT-93\n{PAID}\n{clause}") == []


@pytest.mark.parametrize("original,text", [
    ("款项未能到账", "款项已到账"), ("乙方否认款项已到账", "款项已到账"), ("没有证据显示款项已到账", "款项已到账"),
    ("并无凭证证明货款已支付", "货款已支付"), ("乙方否认已签署", "已签署"),
])
def test_a_page_does_not_turn_a_denial_round(tmp_path, original, text):
    assert shown(tmp_path, f"{K} {original}。", f"{K} {text}。")["pending"]


def far(tmp_path, text, *, tail=f"{K} 货款后被退回。", edit=None, title=None):
    """The page cites the first part only, and what took the payment back stands in a later one."""
    doc = document(tmp_path, 1, "合同.txt", (f"{PAID}\n" + "合成占位。\n" * 800 + tail).encode())
    view, first = summary([doc], text), doc["chunks"][0]
    page = view["pages"][0]
    page.update(source_refs=[first["knowledge_id"]], chunk_refs=[first["id"]], status="published")
    if title:
        page["title"] = title
    if edit:
        view["page_edits"] = {page["id"]: review.StoredRevision(
            content=edit, targets={}, base=review.page_base(page, view), version=99, updated_at="2026-01-01T00:00:00+00:00")}
    assert "退回" not in first["content"]
    return review.project(view, tmp_path, workspace=True)["pages"][0]


def test_every_sentence_outside_the_cited_part_is_shown(tmp_path):
    page = far(tmp_path, PAID, tail=f"{K} 后被解除。\n{K} 货款后被退回。")
    assert "后被解除" in page["content"] and "货款后被退回" in page["content"] and "行" in page["content"].split(NOTE)[1]


def test_many_sentences_are_counted_not_listed(tmp_path):
    page = far(tmp_path, PAID, tail="\n".join(f"{K} 第{i}笔货款被退回。" for i in range(9)))
    assert page["content"].count("> 合同.txt") == 5 and "另有 4 处" in page["content"]


def test_a_title_that_states_it_keeps_the_page_open_to_the_user(tmp_path):
    page = far(tmp_path, "合成占位。", title=f"{K} 货款已付清")
    assert page["title"] == f"{K} 货款已付清" and page["editable"] and "货款后被退回" in page["content"]


def test_the_user_edits_the_page_without_the_note(tmp_path):
    page = far(tmp_path, PAID)
    assert page["editable"] and page["body"] == PAID and NOTE in page["content"]
    page = far(tmp_path, PAID, edit=f"{PAID}{K} 货款后被退回。")
    assert page["edited"] and NOTE not in page["content"] and "body" not in page


def test_a_revision_that_drops_it_is_kept_with_the_note(tmp_path):
    page = far(tmp_path, f"{PAID}{K} 货款后被退回。", edit=PAID)
    assert page["edited"] and page["body"] == PAID and "货款后被退回" in page["content"]


def test_an_excerpt_shown_for_another_reason_tells_it_too(tmp_path):
    page = far(tmp_path, f"{PAID}{K} 金额999元。")
    assert page["pending"] and "货款后被退回" in page["content"]


def test_another_amount_does_not_tell_the_one_added_later():
    text = f"{K} 未记载金额。已支付20元。"
    assert left_out(text, f"{K} 未记载金额，后补记金额为100元。已支付20元。") == [f"{K} 未记载金额，后补记金额为100元"]


def test_a_sentence_about_several_records_belongs_to_each():
    original = f"{SIGNED}合同 QH-HT-94 已签署。{K}，合同 QH-HT-94 均已解除。"
    assert left_out(SIGNED, original) and left_out("合同 QH-HT-94 已签署。", original)
