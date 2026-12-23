"""What the program reads by itself when a question speaks of the case's papers. Synthetic."""
import pytest

from app.services import canvas_ahead, canvas_answer, case_database_review as review
from app.services.knowledge import library, lookup
from tests.test_canvas_flows import ask, total  # noqa: F401  the synthetic books
from tests.test_canvas_library import ASKED, HEAD, PRICE, filed  # noqa: F401

FORM = ["退款登记表\n登记编号：QH-RX-739\n申请人：合成丁", "经核对，合成丁应退还合成甲人民币 8,000.00 元。"]
OTHER = ["催告函\n致合成乙商贸：请于三日内付清货款人民币 61,000.00 元。"]


def looked(ask, question):  # noqa: F811
    asked = ask()
    asked.facts.question = question
    canvas_ahead.read(1, asked.facts, lambda name, given: asked(**given), lambda: review.sides(asked.case, asked.facts))
    return asked


@pytest.mark.parametrize("question", [
    "QH-RX-739 退款到账了吗？", "739 号登记的退款到账了吗？", "登记编号 739 那笔钱退了没有？", "退款登记表里说的钱退了吗？"])
def test_the_paper_and_the_books_are_both_read_before_the_model(ask, filed, question):  # noqa: F811
    filed(FORM, [HEAD, PRICE])
    assert canvas_ahead.wanted(question)
    asked = looked(ask, question)
    said = asked.answer("")
    assert "应退还合成甲人民币 8,000.00 元" in said and "50,000.00" not in said
    assert "| 2026-03-19" in said and "合成丁 | 合成甲 | CNY | 8,000.00" in said
    assert canvas_answer.again(asked.facts, "[[R1]]") is None


def test_a_piece_of_a_paper_s_number_is_no_payment_s(ask, filed):  # noqa: F811
    filed(FORM)
    asked = looked(ask, "QH-RX-739 退款到账了吗？")
    assert "按以下条件没有查到流水：流水号：QH-RX-739" in asked.answer("")
    assert "不是流水号" in asked(trade_no="739") and "没有查到" in asked(trade_no="739")


def test_the_contract_is_compared_whatever_the_model_asks(ask, filed):  # noqa: F811
    filed([HEAD, PRICE])
    asked = looked(ask, ASKED)
    asked(party="合成甲", payee="合成丙物流", summary="运费")
    assert "**两数不相等**" in asked.answer("") and "没有比对" not in asked.answer("")


def test_a_paper_that_is_not_there_is_said_to_be_missing(ask, filed, monkeypatch):  # noqa: F811
    filed(OTHER)
    said = looked(ask, "QH-RX-740 退款到账了吗？").answer("")
    assert "没有出现 QH-RX-740" in said and "61,000.00" not in said and "合成乙商贸" not in said
    said = looked(ask, "催告函里说的欠款，对方付了吗？").answer("")
    assert "| 合成乙商贸 | 合成甲 | CNY | 2 | 71,000.00 |" in said and "金额等于 61,000.00" in said and "没有比对" not in said
    monkeypatch.setattr(lookup, "bind", lambda case: (_ for _ in ()).throw(lookup.Unavailable("closed")))
    assert "知识库现在读不了" in looked(ask, "催告函里的钱付了吗？").answer("")


@pytest.mark.parametrize("question", ["他一共转出去多少钱？", "付给合成丙物流的运费加起来多少，几笔？", "SYN0009 这笔是谁付给谁？", "流水号 SYN-0009 付了多少？",
                                      "5 月 4 日那天发生了什么交易？", "6210000000000012 这个账户收了多少？"])
def test_a_plain_question_of_the_books_is_left_to_the_model(question):
    assert not canvas_ahead.wanted(question)
