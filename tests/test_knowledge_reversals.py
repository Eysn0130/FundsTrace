"""A page that states "已付清" or "已签署" shows the original's own words where it takes that back. All text is synthetic."""
import io

import docx
import openpyxl
import pytest
from knowledge_fixtures import document
from test_knowledge_reference_scope import summary

from app.services.knowledge import review
from app.services.knowledge.reversals import left_out

K, PAID, SIGNED = "合同 QH-HT-93", "合同 QH-HT-93 货款已付清。", "合同 QH-HT-93 已签署。"


NOTE = "## 同一份原件另有说明"


def workbook(rows):
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    book.save(data := io.BytesIO())
    return data.getvalue()


def word(rows):
    paper = docx.Document()
    table = paper.add_table(rows=len(rows), cols=len(rows[0]))
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            table.cell(i, j).text = value or ""
    paper.save(data := io.BytesIO())
    return data.getvalue()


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
    "预付款返还应与投资收益分开记账。", "合同自2026年5月1日起生效，双方协商解除。", "退款由财务部办理。",
    "| 合同编号 | 是否作废 | 退回金额 |\n|---|---|---|\n| QH-HT-93 | 否 | 0.00 |",
])
def test_an_ordinary_clause_takes_nothing_back(clause):
    assert left_out(PAID + SIGNED, (("", f"合同编号：QH-HT-93\n{PAID}\n{clause}"),)) == []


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
    assert left_out(text, (("", f"{K} 未记载金额，后补记金额为100元。已支付20元。"),)) == [("", "", f"{K} 未记载金额，后补记金额为100元。")]


def test_a_sentence_about_several_records_belongs_to_each():
    original = f"{SIGNED}合同 QH-HT-94 已签署。{K}，合同 QH-HT-94 均已解除。"
    assert left_out(SIGNED, (("", original),)) and left_out("合同 QH-HT-94 已签署。", (("", original),))


@pytest.mark.parametrize("name,value,told", [("合同状态", "已作废", True), ("是否作废", "是", True), ("备注", "后被解除", True),
                                            ("是否作废", "否", False), ("合同状态", "正常", False), ("备注", None, False)])
@pytest.mark.parametrize("make", [workbook, word])
def test_an_office_table_is_read_by_its_columns(tmp_path, make, name, value, told):
    data = make([["合同编号", "签署情况", name], ["QH-HT-93", "已签署", value], ["QH-HT-94", "已签署", "已作废"]])
    doc = document(tmp_path, 1, "台账.xlsx" if make is workbook else "台账.docx", data)
    text = review.project(summary([doc], SIGNED), tmp_path)["pages"][0]["content"]
    assert (NOTE in text) == told and (not told or f"{name}：{value}" in text and "第 2 行" in text and "94" not in text)


@pytest.mark.parametrize("tail,told", [
    ("该笔货款至今未被\n退回，双方无争议。", None), ("甲方多次催告，乙方始终不同意\n解除合同。", None),
    ("如乙方逾期交货超过三十日，\n合同解除，货款全额退回甲方。", None), ("经核查，下列事项均不存在：货款退回；合同解除。", None),
    ("后因账号有误，货款于次日被银行退\n回，至今未再支付。", "后因账号有误，货款于次日被银行退回，至今未再支付。"),
    ("以下说法不属实：\n货款已退回；合同已解除。", "以下说法不属实：货款已退回；合同已解除。"),
    ("有人称货款已退回！经查不属实。", "有人称货款已退回！经查不属实。"),
])
def test_a_sentence_is_given_whole(tail, told):
    assert [found[2] for found in left_out(PAID, (("", PAID + tail),))] == ([told] if told else [])


def test_the_place_and_the_record_are_those_of_the_sentence():
    blocks = (("甲", "合同 QH-HT-94 已签署。\n合同已解除。"), ("乙", f"{SIGNED}\n合同已解除。"))
    assert left_out(SIGNED, blocks) == [("QH-HT-93", "乙", "合同已解除。")]


@pytest.mark.parametrize("tail", ["参见合同 QH-HT-94。该合同已作废。", "（参见合同 QH-HT-94，已作废）", "合同 QH-HT-94、合同 QH-HT-93 分别签订。前者已解除。"])
def test_what_is_said_of_the_other_contract_stays_there(tail):
    assert left_out(PAID, (("", PAID + tail),)) == []


@pytest.mark.parametrize("text", ["收益页", "收件地点见资料室。", f"{K} 的乙方联系人李四。", f"{K} 无法确认是否已到账。"])
def test_a_page_that_states_neither_is_left_alone(text):
    assert left_out(text, (("", f"适用范围为商品退款。{K} 尚未收到回单，不能确认是否到账。"),)) == []


def test_the_words_of_the_original_carry_no_markup(tmp_path):
    text = shown(tmp_path, f"{PAID}货款后被退回，见[[合同.txt]]和[回单](http://localhost:8000/a?token=b)。", PAID)["content"]
    assert "[[" not in text and "](" not in text and "://" not in text and "token=" not in text


@pytest.mark.parametrize("make", [workbook, word])
@pytest.mark.parametrize("title,void,told", [("2026年合同台账", "是", True), ("合同签订变更解除台账", "否", False)])
def test_a_title_above_a_table_names_no_column(tmp_path, make, title, void, told):
    data = make([[title, None, None], ["合同编号", "签署情况", "是否作废"], ["QH-HT-93", "已签署", void]])
    doc = document(tmp_path, 1, "台账.xlsx" if make is workbook else "台账.docx", data)
    text = review.project(summary([doc], SIGNED), tmp_path)["pages"][0]["content"]
    assert (NOTE in text) == told and (not told or "合同编号：QH-HT-93，签署情况：已签署，是否作废：是" in text and "第 3 行" in text)


@pytest.mark.parametrize("make", [workbook, word])
def test_a_form_is_read_row_by_row(tmp_path, make):
    data = make([["合同编号", "QH-HT-93"], ["签署情况", "已签署"], ["是否作废", "是"]])
    doc = document(tmp_path, 1, "审批单.xlsx" if make is workbook else "审批单.docx", data)
    text = review.project(summary([doc], SIGNED), tmp_path)["pages"][0]["content"]
    assert "> 是否作废：是" in text and "第 3 行" in text


@pytest.mark.parametrize("tail,told", [
    ("经核查，下列事项均不存在：\n1. 货款已退回；\n2. 合同已解除。", None),
    ("以下说法不属实：\n1. 货款已退回；\n2. 合同已解除。", "以下说法不属实：1. 货款已退回；2. 合同已解除。"),
    ("有下列情形之一的，本合同终止：\n1. 乙方已被注销；\n2. 货款被冻结；\n3. 乙方提供虚假材料。", None),
    ("经向银行、乙方核实，以下情况均不属实，具体为：\n1. 货款已退回；\n2. 合同已解除。",
     "经向银行、乙方核实，以下情况均不属实，具体为：1. 货款已退回；2. 合同已解除。"),
    ("有下列情形之一的，甲方可以解除合同：\n1. 乙方已被注销；\n2. 乙方失联；\n3. 货款被冻结。", None),
    ("问：货款是否已退回？\n答：没有退回。", None),
    ("问：货款后来怎么样？\n答：被银行退回了。", "问：货款后来怎么样？答：被银行退回了。"),
    ("因流程问题，款项被银行退回。", "因流程问题，款项被银行退回。"), ("甲方付款时，银行提示失败。", "甲方付款时，银行提示失败。"),
    ("2、款项于5月9日退回", "2、款项于5月9日退回"), ("如款项被银行退回，甲方应重新支付。", None),
])
def test_lists_and_answers_are_read_with_what_leads_them(tail, told):
    assert [found[2] for found in left_out(PAID, (("", f"{PAID}\n{tail}"),))] == ([told] if told else [])


@pytest.mark.parametrize("more", ["详见流水 LS-2026-001", "见付款凭证 PZ-0508", "参照合同 QH-HT-90 的价格"])
def test_this_payment_stays_with_the_contract_at_hand(more):
    assert left_out(PAID, (("", f"{K} 货款已付清，{more}。该笔货款后被退回。"),)) == [("QH-HT-93", "", "该笔货款后被退回。")]


@pytest.mark.parametrize("more", ["替代合同 QH-HT-90", "补充协议 BC-01 同日签署", "附件 FJ-01 为报价单"])
def test_this_contract_is_the_one_the_sentence_is_about(more):
    assert left_out(SIGNED, (("", f"{K} 已签署，{more}。该合同于5月8日经双方协商解除。"),))


@pytest.mark.parametrize("more", ["验收日期无法确认。", "现有材料不能证明乙方已交货。", "尚未收到发票。", "未能核实经办人。"])
def test_an_open_point_elsewhere_silences_nothing(more):
    assert left_out(PAID + more, (("", f"{PAID}{more}货款于2026年5月8日被银行退回。"),))


@pytest.mark.parametrize("tail,told", [
    ("该笔200元款项未到账。", True), ("经银行核实，200元并未到账。", True), ("后查明200元实际未支付。", True), ("甲方尚欠200元。", True),
    ("退款金额200元。", True), ("退款金额：200元。", True), ("尚未支付520元，已支付200元。", False),
    ("已支付200元，尚欠520元。", False), ("已支付200元，其中100元未到账。", True), ("其中100元未能到账。", True),
])
def test_the_amount_that_was_paid_is_told_from_the_one_that_was_not(tail, told):
    text = f"{K} 已支付200元。"
    assert bool(left_out(text, (("", text + tail),))) == told


@pytest.mark.parametrize("make", [workbook, word])
@pytest.mark.parametrize("name,value", [("合同状态", "已作废"), ("处理结果", "货款被银行退回")])
def test_a_form_with_two_fields_to_a_row_is_read_in_pairs(tmp_path, make, name, value):
    data = make([["合同编号", "QH-HT-93", "签署情况", "已付清"], [name, value, "经办人", "李四"]])
    doc = document(tmp_path, 1, "审批单.xlsx" if make is workbook else "审批单.docx", data)
    text = review.project(summary([doc], PAID), tmp_path)["pages"][0]["content"]
    assert f"> {name}：{value}\n" in text and "李四" not in text.split(NOTE)[1]


@pytest.mark.parametrize("title", ["关于合同 {} 的说明", "一、合同 {} 的履行情况说明", "一、合同 {}", "1. 合同 {}", "# 合同 {}"])
def test_a_heading_says_which_contract_follows(title):
    blocks = tuple((f"第 {n} 段", text) for n, text in enumerate(
        [title.format("QH-HT-93"), PAID, title.format("QH-HT-94"), "货款已付清。", "货款于5月8日被银行退回。"], 1))
    assert left_out(PAID, blocks) == []
    assert left_out("合同 QH-HT-94 货款已付清。", blocks) == [("QH-HT-94", "第 5 段", "货款于5月8日被银行退回。")]


@pytest.mark.parametrize("asked", [K, "QH-HT-93 "])
def test_an_answer_is_about_the_contract_of_its_question(asked):
    blocks = (("", f"{PAID}合同 QH-HT-94 货款已付清。\n问：{asked}的货款后来怎么样？\n答：被银行退回了。"),)
    assert left_out(PAID, blocks) and not left_out("合同 QH-HT-94 货款已付清。", blocks)


@pytest.mark.parametrize("tail", [
    "有下列情形的，甲方可以解除合同：\n1. 乙方注销\n2. 货款冻结\n货款于5月8日被银行退回。",
    "有下列情形的，甲方可以解除合同：\n1. 乙方已被注销；\n2. 货款冻结。\n\n货款于5月8日被银行退回。",
    "因户名不符，处理情况如下：\n1. 货款于5月8日被银行退回。\n2. 如需补付，应当重新申请。",
])
def test_a_list_ends_where_its_items_end(tail):
    found = left_out(PAID, (("", f"{PAID}\n{tail}"),))
    assert len(found) == 1 and "货款于5月8日被银行退回。" in found[0][2] and "解除" not in found[0][2]


def test_a_section_on_the_sources_leaves_the_next_headings_alone():
    blocks = tuple((f"第 {n} 段", text) for n, text in enumerate(
        ["一、核查依据", "根据银行回单核对。", "二、合同 QH-HT-93", PAID, "三、合同 QH-HT-94", "货款已付清。", "货款于5月8日被银行退回。"], 1))
    assert left_out(PAID, blocks) == []
    assert left_out("合同 QH-HT-94 货款已付清。", blocks) == [("QH-HT-94", "第 7 段", "货款于5月8日被银行退回。")]
