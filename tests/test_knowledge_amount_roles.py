"""Check the amount on the retrieved original and on the question-free Wiki page."""
from io import BytesIO

from openpyxl import Workbook
import pytest

from knowledge_fixtures import document, page, record_only
from test_knowledge_projection import _reply

from app.services.knowledge import evidence, review

pytestmark = pytest.mark.usefixtures("record_only")


def check(folder, doc, question, claim, allow):
    chunk = doc["chunks"][0]
    proof = [_reply(doc, chunk)]
    answer, refs, blocked = evidence.verified_answer(folder, [doc], proof, question, claim)
    generated = page("p", "amount", "款项", "summary", claim, [doc["id"]], [chunk["id"]])
    shown = review.project({"documents": [doc], "pages": [generated]}, folder)["pages"][0]
    held = review.ungrounded_claim(claim, chunk["content"], question)
    assert (not blocked, not held, not shown.get("excerpt")) == (allow,) * 3
    if allow:
        assert refs == [doc["id"]] and answer == shown["content"] == claim
        assert shown["anchors"] == {doc["id"]: [0]}
    else:
        assert answer != claim and shown["pending"] and shown["draft"] == claim


@pytest.mark.parametrize("source,role,right,wrong", [
    ("合同总额720元，保证金20元，已支付200元", "合同总额", "720元", "20元"),
    ("合同总额720元，保证金20元，已支付200元", "已支付", "200元", "720元"),
    ("尚未支付520元，已支付200元", "已支付", "200元", "520元"),
    ("已付200元，未付520元", "未付", "520元", "200元"),
    ("约定金额720元，已付200元，尚欠520元", "尚欠", "520元", "720元"),
    ("扣款61元，退款11元", "扣款", "61元", "11元"),
    ("原金额47元，已更正为74元", "更正前的金额", "47元", "74元"),
    ("原金额47元，已更正为74元", "更正后的金额", "74元", "47元"),
    ("转入0.01万元，转出99.99元", "转出", "99.99元", "100元"),
    ("开票金额62美元，收款金额26美元", "收款金额", "USD 26", "62美元"),
    ("实收26元，开票62元", "实收", "26元", "62元"),
])
def test_explicit_role_in_one_record(tmp_path, source, role, right, wrong):
    doc = document(tmp_path, 1, "明细.txt", f"合同K7，{source}。".encode())
    for amount, allow in ((right, True), (wrong, False)):
        check(tmp_path, doc, f"合同K7{role}是多少？", f"合同K7的{role}为{amount}。", allow)


@pytest.mark.parametrize("source,claim,allow", [
    ("转入12美元，转出12元", "转入12元", False),
    ("实收-12元，开票12元", "实收12元", False),
    ("未开票12元", "开票12元", False),
    ("开票和实收合计12元", "实收12元", False),
    ("转入12元，转入21元", "转入12元", False),
    ("金额12元，已更正为21元", "金额12元", False),
    ("已支付12元，现已更正为21元", "已支付12元", False),
    ("原金额12元，尚未更正为21元", "更正后的金额21元", False),
    ("其他合同总额12元", "合同总额12元", False),
    ("金额12元，尚待核实", "金额12元", False),
    ("金额12元，未经核实", "金额12元", False),
    ("甲公司向乙公司已支付12元", "甲公司向乙公司已支付12元", True),
    ("甲公司向乙公司已支付12元", "乙公司向甲公司已支付12元", False),
    ("甲向乙已支付12元", "乙向甲已支付12元", False),
    ("甲方已支付12元给乙方", "甲方已支付12元给丙方", False),
    ("收款人甲公司，金额12元", "收款人乙公司，金额12元", False),
    ("收款人为甲某，金额12元", "收款人为乙某，金额12元", False),
    ("甲方已支付12元", "乙方已支付12元", False),
    ("金额人民币1.002万", "金额10,020元", True),
    ("金额人民币1.002万", "金额1.002元", False),
    ("金额2美元", "金额USD 2亿", False),
    ("金额-人民币2万", "金额20000元", False),
    ("金额−人民币2万", "金额-20000元", True),
    ("金额负12元", "金额12元", False),
    ("金额人民币12千元", "金额12元", False),
    ("金额(亿美元)：0.03", "金额300万美元", True),
    ("金额12元", "金额（元）=12", True),
    ("金额12元", "金额（万元）=12", False),
    ("金额12元", "金额（元）：21", False),
    ("金额12元", "金额（单位：元）：21", False),
    ("金额12元", "金额（分）：12", False),
    ("金额12万元", "金额（万元）：12元", False),
    ("金额12元", "金额=12", False),
    ("金额12元", "：12", False),
    ("金额12元", " 12", False),
    ("金额12元", "，12", False),
    ("金额12元。K7金额12.00元", "金额12元", True),
    ("金额12元。K7金额12美元", "金额12元", False),
    ("金额12元。K7金额21元", "金额12元", False),
])
def test_same_amount_is_not_proof_of_the_same_assertion(tmp_path, source, claim, allow):
    doc = document(tmp_path, 1, "核对.txt", f"合同K7，{source}。".encode())
    check(tmp_path, doc, "合同K7的金额？", f"合同K7{claim}。", allow)


@pytest.mark.parametrize("first,second,record,allow", [
    ("金额12元。", None, "A2", False),
    ("合同A2金额12元。", None, "A2", True),
    ("A2　金额12元。", None, "A2", True),
    ("合同K7，金额12元。", None, "K7", True),
    ("合同K7，金额12元。", "备注", "K7", True),
    ("合同K7", "金额12元。", "K7", True),
    ("合同K7。", "合同K8金额12元。", "K7", False),
    ("合同K7。", "合同K8金额12元。", "K8", True),
])
def test_coordinates_never_supply_an_identifier(tmp_path, first, second, record, allow):
    book = Workbook()
    book.active["A2"] = first
    book.active["B2"] = second
    stream = BytesIO()
    book.save(stream)
    doc = document(tmp_path, 1, "明细.xlsx", stream.getvalue())
    question = f"合同{record}金额？"
    check(tmp_path, doc, question, f"合同{record}金额12元。", allow)
    positions = evidence.source_positions([(doc, doc["chunks"][0])], question)
    if record == "A2":
        # After the carrier's "A2　", only the actual value can be cited.
        offset = 3 + first.find("A2")
        assert positions == ({doc["id"]: (0, offset, offset + 2)} if allow else {})


@pytest.mark.parametrize("source,claim,allow", [
    ("合同K8，合同K7，合计金额12元", "合同K7金额12元", False),
    ("合同K8、合同K7合计12元", "合同K7金额12元", False),
    ("合同K8金额3元，合同K7金额9元", "合同K7金额9元", True),
    ("合同K8金额3元，合同K7金额9元，合计12元", "合同K7金额9元", True),
    ("合同K8金额3元，合同K7，合计12元", "合同K7金额12元", False),
    ("合同K7甲方向乙方支付12元，乙方向甲方支付9元", "合同K7甲方向乙方支付12元", True),
    ("合同K7甲方向乙方支付12元，乙方向甲方支付9元", "合同K7甲方向乙方支付9元", False),
    ("合同K7甲方向乙方支付12元，乙方向甲方支付9元", "合同K7支付9元", False),
    ("金额12元", "A2　金额12元", False),
    ("合同K7金额12元。订单K7金额12元", "K7金额12元", False),
    ("合同K7金额12元。订单K7金额21元", "合同K7金额12元", True),
    ("订单K7金额12元。K7金额12元", "合同K7金额12元", False),
    ("合同AA-120金额12元。AA-120金额12.00元", "合同AA-120金额12元", True),
    ("合同AA-120金额12元。AA-120金额12.00元", "AA-120金额12元", True),
    ("合同AA-120金额12元。AA-120金额12美元", "合同AA-120金额12元", False),
])
def test_only_equivalent_support_can_be_combined(tmp_path, source, claim, allow):
    doc = document(tmp_path, 1, "登记.txt", (source + "。").encode())
    check(tmp_path, doc, "金额？", claim + "。", allow)
