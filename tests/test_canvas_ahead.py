"""What the program reads by itself when a question names one of the case's documents. Synthetic."""
import pytest

from app.services import canvas_ahead, canvas_answer, canvas_flows, canvas_library as library_of, case_database_review as review
from app.services.knowledge import library, lookup
from tests.test_canvas_flows import ask  # noqa: F401  the synthetic books
from tests.test_canvas_library import ASKED, HEAD, PRICE, filed  # noqa: F401

FORM = ["退款登记表\n登记编号：QH-RX-739\n申请人：合成丁", "经核对，合成丁应退还合成甲人民币 8,000.00 元。"]
DEMAND = ["催告函\n致合成乙商贸：请于三日内付清货款人民币 61,000.00 元。"]
TALK = ["询问笔录\n问：钱去哪了？\n答：都用于日常开支。"]
MEETING = ["会议记录\n2026年3月讨论退款，运费报价 990.00 元。"]
OTHERS = "合成乙商贸", "合成丙物流", "合成丁", "合成戊咨询"


def looked(ask, question):  # noqa: F811
    asked = ask()
    asked.facts.question = question
    revision = review.analysis_snapshot.revision(asked.case)
    canvas_ahead.read(asked.case, asked.facts, lambda name, given: asked(**given), lambda: review.sides(asked.case, revision, asked.facts))
    return asked


@pytest.mark.parametrize("question", [
    "QH-RX-739 退款到账了吗？", "739 号登记的退款到账了吗？", "登记编号 739 那笔钱退了没有？", "退款登记表里说的钱退了吗？"])
def test_the_document_and_the_books_are_both_read_before_the_model(ask, filed, question):  # noqa: F811
    filed(FORM, [HEAD, PRICE], MEETING)
    asked = looked(ask, question)
    said = asked.answer("")
    assert "应退还合成甲人民币 8,000.00 元" in said and "50,000.00" not in said and "990.00" not in said
    assert "| 2026-03-19" in said and "合成丁 | 合成甲 | CNY | 8,000.00" in said
    assert "没有比对" not in said and canvas_answer.again(asked.facts, "[[R1]]") is None


def test_a_piece_of_a_document_s_number_is_no_payment_s(ask, filed):  # noqa: F811
    filed(FORM)
    asked = looked(ask, "QH-RX-739 退款到账了吗？")
    assert "按以下条件没有查到流水：流水号：QH-RX-739" in asked.answer("")
    assert "不是流水号" in asked(trade_no="739") and "没有查到" in asked(trade_no="739")


@pytest.mark.parametrize("documents, question", [
    ([FORM], "014 号登记的退款到账了吗？"), ([["费用说明\n办公费 1,739.00 元，合成乙商贸代付。"]], "739 号登记的退款到账了吗？"), ([FORM], "登记编号 740 的退款到账了吗？")])
def test_a_short_number_is_taken_for_nothing_else(ask, filed, documents, question):  # noqa: F811
    filed(*documents)
    asked = looked(ask, question)
    said = asked.answer("")
    assert "没有出现" in said and "付款方" not in said and "应退还" not in said and "办公费" not in said
    assert "知识库里没有这个编号" in asked.facts.nowhere and "流水号" not in asked.facts.nowhere


def test_every_number_that_is_missing_is_named(ask, filed):  # noqa: F811
    filed(FORM)
    said = looked(ask, "QH-RX-739 和 QH-RX-740 的退款都到账了吗？").answer("")
    assert "没有出现 QH-RX-740" in said and "应退还合成甲" in said


@pytest.mark.parametrize("question", [
    "2026年3月退款有几笔？", "合成甲收到的退款有哪些？", "知识库里有什么资料？", "合同里写的价款是多少？", "付给合成丁的秘书工资多少？", "转账记录有哪些？",
    "他一共转出去多少钱？", "流水号 SYN-0009 付了多少？", "第 123 号流水是什么？", "302 号房的租金付了吗？", "你好", "谢谢",
    "本案2026年3月一共收了多少？", "本案8000元是谁付的？", "涉案 800 万元去哪了？", "备案2026年的钱有多少？", "编号 12345 的那笔钱是谁付的？",
    "付给合成乙商贸的运输合同款有多少？", "合成丁的运输合同签了多少钱？", "付给乙商贸的运输合同款有多少？", "付给乙商贸的合同款有多少？", "付给某某建材的运输合同款有多少？", "乙公司的运输合同签了多少钱？", "合成乙的合同签了多少钱？", "乙公司的《运输合同》签了多少钱？", "采购合同签了多少钱？", "6210000000000012 这个账户收了多少？",
    "付给某某物流的运输合同款有多少？", "某某物流的运输合同签了多少钱？", "乙公司的那份运输合同签了多少钱？", "乙公司的“运输合同”签了多少钱？",
    "付给某某建材运输合同款有多少？", "付给乙的运输合同款有多少？"])
def test_where_no_one_document_is_meant_nothing_is_said_and_the_model_goes_on(ask, filed, question):  # noqa: F811
    filed(FORM, MEETING, TALK, [HEAD.replace("甲方", "运输合同\n甲方"), PRICE], ["咨询合同\n合同编号：QH-HT-22"])
    asked = looked(ask, question)
    assert not asked.facts.blocks and not asked.facts.documents and not asked.facts.nowhere and not asked.facts.used


def test_a_document_called_by_its_kind_is_the_only_one_of_it(ask, filed):  # noqa: F811
    filed(FORM, TALK)
    said = looked(ask, "笔录里怎么说钱的？").answer("")
    assert "都用于日常开支" in said and "应退还" not in said and "没有查到" not in said


def test_an_amount_is_looked_for_in_its_currency_and_with_the_party_only(ask, filed):  # noqa: F811
    filed(["退款登记表\n登记编号：QH-RX-739", "合成丁应退还人民币 700.00 元。"])
    said = looked(ask, "QH-RX-739 退款到账了吗？").answer("")
    assert "没有查到流水：流水号：QH-RX-739；摘要含“QH-RX-739”；往来涉及：合成丁；币种：CNY；金额等于 700.00" in said
    filed(["退款登记表\n登记编号：QH-RX-739", "合成己应退还人民币 8,000.00 元。"])
    said = looked(ask, "QH-RX-739 退款到账了吗？").answer("")
    assert "没有认出" in said and "合成丁" not in said and "合成戊咨询" not in said


def test_what_the_model_is_asked_once_is_still_asked(ask, filed):  # noqa: F811
    filed(FORM)
    asked = looked(ask, "QH-RX-739 说的合成丁的钱到账了吗？")
    assert "“合成丁”是本案的对方" in asked(money="本方收入，别人给了本方钱")


def test_the_contract_is_compared_whatever_the_model_asks(ask, filed):  # noqa: F811
    filed([HEAD, PRICE])
    asked = looked(ask, ASKED)
    assert "金额等于" not in asked.answer("")
    asked(party="合成甲", payee="合成丙物流", summary="运费")
    assert "**两数不相等**" in asked.answer("") and "没有比对" not in asked.answer("")


def test_a_named_party_is_looked_up_where_the_contract_is_missing(ask, filed, monkeypatch):  # noqa: F811
    filed([HEAD, PRICE])
    asked = looked(ask, "合同 QH-HT-99 约定付给合成丙物流多少，实际付了多少？")
    said = asked.answer("")
    assert "没有出现 QH-HT-99" in said and "4,731.25" in said and "50,000.00" not in said and not asked.facts.nowhere
    monkeypatch.setattr(lookup, "bind", lambda case: (_ for _ in ()).throw(lookup.Unavailable("closed")))
    asked = looked(ask, "QH-RX-740 退款到账了吗？")
    assert "知识库现在读不了" in asked.answer("") and not asked.facts.nowhere


def test_a_question_beside_the_one_with_a_number_is_named_as_not_looked_up(ask, filed):  # noqa: F811
    filed([HEAD, PRICE])
    said = looked(ask, "合成甲和合成丁的合同借款金额是多少？项目代号 QH-HT-99 的预算是多少？").answer("")
    assert "没有出现 QH-HT-99" in said and "没有去查“合成甲和合成丁的合同借款金额是多少”，请单独再问" in said
    assert "没有去查" not in looked(ask, "合同 QH-HT-99 约定付给合成丙物流多少，实际付了多少？请标出处。").answer("")


def test_what_is_not_about_money_is_not_asked_of_the_books(ask, filed):  # noqa: F811
    filed([HEAD, PRICE, "第四条 交货地点为合成市一号库。"])
    said = looked(ask, "合同 QH-HT-21 约定在哪里交货？").answer("")
    assert "合成市一号库" in said and "付款方" not in said and "流水" not in said


def test_the_books_are_not_opened_where_no_document_is_named(ask, filed, monkeypatch):  # noqa: F811
    filed(FORM, [HEAD, PRICE])
    monkeypatch.setattr(review, "sides", lambda *args: pytest.fail("opened"))
    assert not looked(ask, "你好").facts.used


def test_a_long_run_of_letters_is_read_at_once():
    from time import perf_counter
    began = perf_counter()
    assert canvas_ahead.numbers("单号 " + "a" * 2000 + " 查一下") == ([], [], [])
    assert perf_counter() - began < 1
    assert canvas_ahead.numbers("订单编号 AB12-3 号，登记编号 739 号，编号 4567") == ([], ["739"], ["4567"])


def test_a_name_within_a_longer_one_is_another_s(ask, filed):  # noqa: F811
    filed(["借款说明\n合成丁香公司借到合成甲人民币 8,000.00 元。"])
    said = looked(ask, "借款说明上的钱还了没有？").answer("")
    assert "合成丁香公司借到" in said and "认不准是不是" in said and "2026-03-19" not in said


@pytest.mark.parametrize("text, is_named", [
    *((f"合成丁{one}人民币 8,000.00 元", True) for one in (
        "尚欠", "应退还", "同意退还", "承诺归还", "归还", "本人欠", "共欠合成甲", "仍欠", "未还", "应全部退还", "应将款项全部退还合成甲", "已全部归还", "所欠合成甲", "应向本公司退还", "应退还公司", "应通过银行退还", "先生应退还", "借到合成甲", "：", "")),
    *((f"合成丁{one}借到合成甲人民币 8,000.00 元", False) for one in (
        "香公司", "未来科技公司", "收藏品公司", "借贷有限公司", "因特网服务部", "从业服务社", "退税代理公司", "应急救援公司", "国", "向阳饭店", "律师事务所", "和平饭店"))])
def test_who_a_document_speaks_of(text, is_named):
    assert library_of.named(text, "合成丁", {"合成甲", "合成丁"}) is is_named


def test_a_document_known_by_its_kind_alone_is_quoted_only(ask, filed):  # noqa: F811
    filed([HEAD.replace("甲方", "运输合同\n甲方"), PRICE])
    asked = looked(ask, "合同款付了多少？")
    assert "50,000.00" in asked.answer("") and not asked.facts.found()


def test_the_rest_of_the_question_is_still_open_where_the_number_is_nowhere(ask, filed):  # noqa: F811
    filed(FORM)
    asked = looked(ask, "QH-RX-740 退款到账了吗？另外他三月一共收了多少钱？")
    assert "没有出现 QH-RX-740" in asked.answer("") and not asked.facts.nowhere


def test_out_of_time_is_told(ask, filed, monkeypatch):  # noqa: F811
    filed(FORM)
    monkeypatch.setattr(canvas_ahead, "SECONDS", 0)
    asked = ask()
    asked.facts.question = "QH-RX-740 退款到账了吗？"
    revision = review.analysis_snapshot.revision(asked.case)
    assert canvas_ahead.read(asked.case, asked.facts, None, lambda: review.sides(asked.case, revision, asked.facts))
    assert not asked.facts.nowhere
    assert "没有在流水里全部查完" in asked.answer("")


@pytest.mark.parametrize("line", ["合成丁应全部退还合成甲人民币 8,000.00 元。", "合成丁所欠合成甲人民币 8,000.00 元已到期。"])
def test_common_wordings_of_a_debt_are_read(ask, filed, line):  # noqa: F811
    filed(["退款说明\n" + line])
    said = looked(ask, "退款说明里的钱退了吗？").answer("")
    assert "2026-03-19" in said and "认出" not in said and "认不准" not in said


@pytest.mark.parametrize("question", ["运输合同和流水的金额一致吗？", "付给对方的运输合同款有多少？", "这份运输合同签了多少钱？", "双方的运输合同签了多少钱？",
    "看一下丙物流的运输合同签了多少钱", "运输合同里约定的合成丙物流的运费付了吗？",
    "请问合同签了多少钱？", "查一下合同签了多少钱？", "帮我查合同签了多少钱？", "本案合同签了多少钱？",
    "一共付给丙物流的运输合同款有多少？", "总共付给了丙物流的运输合同款有多少？", "我想知道丙物流的运输合同签了多少钱？", "乙方的运输合同款是多少？"])
def test_words_for_no_one_are_no_other_party(ask, filed, question):  # noqa: F811
    filed([HEAD.replace("甲方", "运输合同\n甲方"), PRICE])
    assert "50,000.00" in looked(ask, question).answer("")


@pytest.mark.parametrize("line, asked_of, left", [
    ("合成丁拖欠合成甲人民币 8,000.00 元，合成丙物流应退还合成甲人民币 500.00 元。", ["合成丙物流"], ["合成丁"]),
    ("合成乙商贸、合成丙物流、合成丁应退还合成甲人民币 8,000.00 元。", ["合成丙物流", "合成丁"], ["合成乙商贸"])])
def test_whoever_of_the_document_was_not_looked_for_is_named(ask, filed, line, asked_of, left):  # noqa: F811
    filed(["退款说明\n" + line])
    said = looked(ask, "退款说明里的钱退了吗？").answer("")
    note = next(one for one in said.splitlines() if "没有按它去查" in one)
    assert all(name in note for name in left) and not any(name in note for name in asked_of)


def test_a_document_and_a_party_both_named_are_read(ask, filed):  # noqa: F811
    filed(DEMAND)
    for question in ("催告函里说的合成乙商贸欠的钱付了吗？", "催告函里提到的合成乙商贸付钱了吗？"):
        assert "| 合成乙商贸 | 合成甲 | CNY |" in looked(ask, question).answer("")


@pytest.mark.parametrize("texts, question, said", [
    (["谈话笔录\n问：钱去哪了？\n答：都用于日常开支。"], "{}笔录里怎么说钱的？", ("询问", "讯问", "调查")),
    ([HEAD.replace("甲方", "运输合同\n甲方"), PRICE], "{}合同签了多少钱？", ("备案", "采购"))])
def test_another_kind_is_not_the_only_one_there_is(ask, filed, texts, question, said):  # noqa: F811
    filed(texts)
    assert looked(ask, question.format("")).facts.documents
    for kind in said:
        assert not looked(ask, question.format(kind)).facts.documents, kind


def test_the_end_of_a_companys_name_is_no_ones():
    others, text = {"合成乙商贸有限公司", "合成丙物流有限公司"}, "托运方：合成甲\n承运方：合成丙物流有限公司"
    for question, other in (("付给某某建材有限公司的运输合同款有多少？", True), ("付给合成丙物流有限公司的运输合同款有多少？", False),
                            ("付给丙物流有限公司的运输合同款有多少？", False), ("付给合成乙商贸有限公司的运输合同款有多少？", True)):
        assert library_of._someone_else(question.replace("运输合同", " 《 "), text, others, {"合成甲"}) is other, question


def test_one_name_within_another_is_still_named_beside_it():
    facts = canvas_flows.Facts(own={"合成甲"})
    others = ["合成丁", "合成丁香公司"]
    assert canvas_ahead._parties("合成丁应退还 8,000 元，由合成丁香公司担保", others, facts) == others
    assert canvas_ahead._parties("合成丁香公司应退还 8,000 元", others, facts) == ["合成丁香公司"]
    assert not canvas_ahead._parties("合成甲乙公司应退还 8,000 元", ["合成甲乙"], canvas_flows.Facts(own={"合成甲乙公司"}))


def test_a_party_that_is_not_made_out_is_named_without_an_amount_and_a_long_list_is_cut(ask, filed):  # noqa: F811
    filed(["退款说明\n合成丁拖欠合成甲货款未退。"])
    assert "资料里有“合成丁”的字样" in looked(ask, "退款说明里的钱退了吗？").answer("")
    assert canvas_ahead._few([str(at) for at in range(7)]) == "“0、1、2、3、4”等 7 个对方"
