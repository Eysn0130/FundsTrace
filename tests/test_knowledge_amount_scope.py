"""An amount found in the original is still wrong when the answer gives it to another matter, person or period."""
import pytest

from app.services.knowledge import evidence
from knowledge_fixtures import document
from test_knowledge_citation_binding import _reply

HEAD = "登记编号 QH-RX-739，原订单为 QH-0071。\n"
SOURCE = HEAD + "本次退款申请登记的金额为人民币 8600.00 元。\n尚未收到收款方银行入账回单，不能确认是否实际到账。\n"


def held(folder, source, answer, question="QH-RX-739 申请了多少钱？"):
    doc = document(folder, 1, "登记.md", source.encode())
    diagnostics = {}
    _, _, stopped = evidence.verified_answer(folder, [doc], [_reply(doc, doc["chunks"][0])], question, answer,
                                             diagnostics=diagnostics)
    return stopped and diagnostics["guard_reason"]


@pytest.mark.parametrize("answer", [
    "两份申请的金额合计为 8600.00 元。", "另案申请金额为 8600.00 元。", "另一笔申请金额为 8600.00 元。",
    "张三的申请金额为 8600.00 元。", "每月申请金额为 8600.00 元。", "另案，申请金额为 8600.00 元。",
    "两份申请合计，金额为 8600.00 元。", "申请金额为 8600.00 元，这是另案的。", "申请金额为 8600.00 元（另案）。",
    "申请金额为 8600.00 元/月。", "申请金额为 8600.00 元，每月一次。", "另一笔申请：\n申请金额为 8600.00 元。",
    "## 另案\n申请金额为 8600.00 元。", "下面是另一笔。申请金额为 8600.00 元。",
    "| 事项 | 申请金额 |\n|---|---|\n| 另案 | 8600.00 元 |",
    # Writing the number down does not make the qualifier true.
    "QH-RX-739 的另一笔申请金额为 8600.00 元。", "QH-RX-739 每月申请金额为 8600.00 元。",
    "QH-RX-739 中张三的申请金额为 8600.00 元。", "QH-RX-739 第一期申请金额为 8600.00 元。",
    "QH-RX-739 剩余申请金额为 8600.00 元。", "QH-RX-739 合计申请金额为 8600.00 元。",
])
def test_an_amount_is_not_given_to_anything_the_original_does_not_name(tmp_path, answer):
    assert held(tmp_path, SOURCE, answer) == "amount_scope"


@pytest.mark.parametrize("answer", [
    "8600.00 元。", "申请金额为 8600.00 元。", "申请了 8600.00 元。", "共申请 8600.00 元。", "申请总额为 8600.00 元。",
    "该笔退款申请金额为 8600.00 元。", "上述申请金额为 8600.00 元。", "您查询的申请金额为 8600.00 元。",
    "原文显示申请金额为 8600.00 元。", "登记表载明申请金额为 8600.00 元。", "《登记.md》中，申请金额为 8600.00 元。",
    "因此申请金额为 8600.00 元。", "结论：申请金额为 8600.00 元。", "申请金额为人民币捌仟陆佰元整。", "申请金额为 0.86 万元。",
    "根据检索到的原文信息：\n\n1. **申请金额**：QH-RX-739 申请的金额为 **人民币 8600.00 元**。",
    "申请金额为 8600.00 元，但无法确认是否到账。",
    "申请金额为 8600.00 元，尚未收到收款方银行入账回单，不能确认是否实际到账。",
])
def test_ordinary_wording_of_the_same_amount_is_let_through(tmp_path, answer):
    assert not held(tmp_path, SOURCE, answer)


@pytest.mark.parametrize("statement", [
    "本次每月退款申请登记的金额为人民币 8600.00 元。", "本次另案退款申请登记的金额为人民币 8600.00 元。",
    "本次第一期退款申请登记的金额为人民币 8600.00 元。", "本次两份退款申请登记的金额合计为人民币 8600.00 元。",
])
def test_a_limit_stated_by_the_original_is_not_dropped(tmp_path, statement):
    assert held(tmp_path, HEAD + statement + "\n", "申请金额为 8600.00 元。") == "amount_scope"


@pytest.mark.parametrize("answer", ["另案申请金额为 8600.00 元。", "张三的申请金额为 8600.00 元。"])
def test_a_word_from_elsewhere_in_the_original_does_not_help(tmp_path, answer):
    source = HEAD + "本次退款申请登记的金额为人民币 8600.00 元，与另案、张三每月两份合计无关。\n"
    assert held(tmp_path, source, answer) == "amount_scope"


@pytest.mark.parametrize("label", ["价款", "预付款", "保证金", "违约金", "手续费"])
@pytest.mark.parametrize("word", ["另案", "张三的", "每月", "第一期"])
def test_every_named_amount_is_covered(tmp_path, label, word):
    source, question = f"合同 QH-HT-21 {label}为 8600.00 元。\n", f"合同 QH-HT-21 的{label}是多少？"
    assert not held(tmp_path, source, f"合同 QH-HT-21 {label}为 8600.00 元。", question)
    assert held(tmp_path, source, f"合同 QH-HT-21 {word}{label}为 8600.00 元。", question) == "amount_scope"


def test_a_clause_on_another_matter_may_accompany_the_amount(tmp_path):
    source = SOURCE + "补件代码 YS-4826。\n"
    assert not held(tmp_path, source, "登记金额为人民币 8600.00 元，补件代码 YS-4826。")


@pytest.mark.parametrize("raw,right,wrong", [
    ("12345.67元", ["12,345.67 元", "¥12345.67", "RMB 12345.67", "人民币 12345.67 元整", "12345.67元（大写：壹万贰仟叁佰肆拾伍元陆角柒分）",
                    "壹万贰仟叁佰肆拾伍圆陆角柒分", "12345.67元，币种：人民币", "1.234567万元"],
     ["12345.76元", "壹万贰仟叁佰肆拾伍元柒角陆分", "12345.67元（大写：壹万贰仟叁佰肆拾伍元陆角）", "12345.67美元",
      "-12345.67元", "12345.67元，币种：美元", "12345.67万元"]),
    ("-100元", ["负100元", "负 人民币 100 元", "− 100元", "-¥100", "负壹佰元整"], ["100元", "壹佰元整", "负壹佰元伍角"]),
    ("人民币100.05元", ["壹佰元零伍分", "人民币壹佰元零伍分", "100.05元（小写），壹佰元零伍分（大写）"], ["壹佰元伍角", "壹佰零伍元"]),
    ("900美元", ["900.00美元", "USD 900", "玖佰美元"], ["900元", "玖佰元整", "人民币900元", "900欧元"]),
])
def test_any_correct_way_to_write_an_amount_is_the_same_amount(tmp_path, raw, right, wrong):
    doc = document(tmp_path, 1, "合同.txt", f"合同 AA-100，金额{raw}。合同 BB-200，金额7元。".encode())
    for text, allowed in [(t, True) for t in right] + [(t, False) for t in wrong]:
        reply = _reply(doc, doc["chunks"][0])
        stopped = evidence.verified_answer(tmp_path, [doc], [reply], "合同 AA-100 的金额是多少？", f"合同 AA-100 的金额为{text}。")[2]
        assert stopped != allowed, text


@pytest.mark.parametrize("answer", [
    "申请金额为人民币 8600.00 元三人。", "申请金额为人民币 8600.00 元两次。", "申请金额为人民币 8600.00 元陆一。",
])
def test_a_numeral_beside_an_amount_is_not_part_of_it(tmp_path, answer):
    assert held(tmp_path, SOURCE, answer) == "amount_scope"


def test_a_name_made_of_numerals_is_not_an_amount(tmp_path):
    source = "合同 QH-HT-21 违约金为人民币 8600.00 元。\n"
    question = "合同 QH-HT-21 的违约金是多少？"
    assert held(tmp_path, source, "合同 QH-HT-21 违约金万三为人民币 8600.00 元。", question) == "amount_scope"
    assert not held(tmp_path, source, "合同 QH-HT-21 违约金为人民币 8600.00 元。", question)


def test_long_blanks_do_not_change_the_words_of_a_clause(monkeypatch):
    seen = []
    figure = evidence._FIGURE
    monkeypatch.setattr(evidence, "_FIGURE", type("Spy", (), {"sub": lambda _, by, text: seen.append(text) or figure.sub(by, text)})())
    assert evidence._scope_words("违约金" + " " * 800 + "为 100.00 元") == evidence._scope_words("违约金 为 100.00 元")
    assert seen and all("  " not in text for text in seen)
