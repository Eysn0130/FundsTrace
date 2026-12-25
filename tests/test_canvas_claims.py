"""What the case's papers say was paid, beside what the books have. Synthetic."""
from decimal import Decimal

import pytest

from app.services import canvas_ahead, canvas_answer, canvas_claims, canvas_library as papers, case_database_review as review
from app.services.knowledge import lookup
from tests.test_canvas_flows import ask  # noqa: F401  the synthetic books
from tests.test_canvas_library import filed  # noqa: F401

RECORD = ["询问笔录\n编号：QH-BL-8\n问：合成丁是否退回过款项？\n答：退过一次，金额是 8,000.00 元，日期为 2026-03-19。\n"
          "问：合成戊咨询付给合成甲多少钱？\n答：合成戊咨询说付了 600.00 元。"]
COSTS = ["费用清单\n设备押金 3,000.00 元。\n费用合计 9,750.50 元。"]


def looked(ask, question, *more):  # noqa: F811
    """The whole of what the program reads before the model, then what the model asks for, and the answer."""
    asked = ask()
    asked.facts.question = question
    revision = review.analysis_snapshot.revision(asked.case)
    sides = lambda: review.sides(asked.case, revision, asked.facts)  # noqa: E731
    run = lambda name, given: asked(**given)  # noqa: E731
    canvas_ahead.read(asked.case, asked.facts, run, sides)
    canvas_ahead.settle(asked.case, asked.facts, run, sides, lambda *one: review.stands(asked.case, revision, asked.facts, *one))
    for given in more:
        asked.tools["library_search"].run(given) if "query" in given else asked(**given)
    return asked, asked.answer("")


@pytest.mark.parametrize("question", [
    "合成戊咨询说付给合成甲多少钱？流水里实际是多少？", "笔录里说合成戊咨询付给合成甲多少？和流水对得上吗？", "戊咨询说付了多少钱？实际付了多少？"])
def test_a_difference_is_stated_with_both_numbers_and_where_each_stands(ask, filed, question):  # noqa: F811
    filed(RECORD, COSTS)
    _, said = looked(ask, question)
    line = next(one for one in said.splitlines() if one.startswith("- 资料"))
    assert "资料《资料1.docx》写的是 CNY 600.00" in line and "流水里 合成戊咨询 付给" in line and "CNY 8,000.00（1 笔）" in line
    assert "比资料多 CNY 7,400.00，**两数不相等**" in line and said.startswith("**资料与流水对照**")
    # Each with its source: the passage, and the record with its place in the original.
    assert "> 答：合成戊咨询说付了 600.00 元。" in said and "ftrow:" in said and "2026-01-28 11:11:11" in said
    assert "退过一次" not in line and "| 合成丁 |" not in said


def test_a_match_is_stated_too(ask, filed):  # noqa: F811
    filed(RECORD)
    _, said = looked(ask, "询问笔录里说合成丁退回多少钱？流水里能查到吗？")
    line = next(one for one in said.splitlines() if one.startswith("- 资料"))
    assert "写的是 CNY 8,000.00" in line and "**两数相等**" in line and "日期不同" not in line and "USD 700.00" in line
    assert "> 问：合成丁是否退回过款项？\n>\n> 答：退过一次，金额是 8,000.00 元" in said
    assert "合成戊咨询" not in said.split("**资料《")[0] and "金额等于 600" not in said


def test_the_day_may_differ_where_the_amount_does_not(ask, filed):  # noqa: F811
    filed([RECORD[0].replace("2026-03-19", "2026-03-12")])
    assert "**日期不同**：资料写的是 2026-03-12，流水是 2026-03-19" in looked(ask, "笔录里说合成丁退回多少钱？流水里能查到吗？")[1]


@pytest.mark.parametrize("answer, said", [
    ("合成丙物流退给我 300.00 元。", "**两边对不上**"), ("合成丙物流没有退过 300.00 元。", "没有付、没有退或尚欠"), ("不记得了。", "没有找到写明 合成丙物流 这笔钱金额")])
def test_a_value_missing_on_either_side_is_said(ask, filed, answer, said):  # noqa: F811
    filed(["询问笔录\n问：合成丙物流退过钱吗？\n答：" + answer])
    shown = looked(ask, "合成丙物流说退了多少钱？流水里实际是多少？", {"payer": "合成丙物流"})[1]
    assert said in shown and "**两数相等**" not in shown and "**两数不相等**" not in shown


def test_one_of_several_payments_may_be_the_one_meant(ask, filed):  # noqa: F811
    filed(["询问笔录\n问：合成甲付给合成丙物流多少钱？\n答：付了 990.00 元。"])
    said = looked(ask, "笔录里说合成甲付给合成丙物流多少钱？流水里实际多少？")[1]
    assert "**两数不相等**" in said and "其中有 1 笔正好是这个数（2026-03-01 10:10:10）" in said


def test_two_papers_that_differ_are_both_given(ask, filed):  # noqa: F811
    filed(RECORD, ["情况说明\n合成戊咨询付给合成甲 8,000.00 元。"])
    said = looked(ask, "合成戊咨询说付给合成甲多少钱？流水里实际是多少？")[1]
    assert "资料1.docx》写的是 CNY 600.00" in said and "资料2.docx》写的是 CNY 8,000.00" in said
    assert said.count("**两数不相等**") == 1 and said.count("**两数相等**") == 1


def test_the_sides_of_a_contract_are_read_by_their_names(ask, filed):  # noqa: F811
    filed(["借款合同\n出借人（甲方）：合成甲　　借款人（乙方）：合成丁\n第一条 甲方向乙方出借人民币 9,000.00 元。\n逾期的，每日支付违约金 20.00 元。"])
    said = looked(ask, "借款合同写的借款是多少，合成甲实际付给合成丁多少钱？")[1]
    line = next(one for one in said.splitlines() if one.startswith("- 资料"))
    assert "9,000.00" in line and "合成甲 付给 合成丁" in line and "少 CNY 1,000.00，**两数不相等**" in line and "20.00" not in line


def test_what_a_paper_says_is_answered_without_payments_nobody_asked_for(ask, filed):  # noqa: F811
    filed(RECORD, COSTS)
    question = "设备押金是多少钱？费用合计是多少？"
    asked, said = looked(ask, question, {"query": "设备押金 费用合计"}, {"order": "金额从大到小"})
    assert "3,000.00" in said and "9,750.50" in said and "付款方" not in said and "流水" not in said
    asked, _ = looked(ask, question, {"query": "设备押金 费用合计"})
    assert canvas_answer.again(asked.facts, "[[R1]]") is None
    said = looked(ask, question, {"summary": "设备押金"}, {"query": "设备押金 费用合计"})[1]
    assert "9,750.50" in said and "流水" not in said and "备注" not in said
    # Payments with the question's own word in them, and a paper that says nothing of it, leave the books in.
    assert "付款方" in looked(ask, "运费是多少钱？", {"query": "费用清单"}, {"summary": "运费"})[1]
    assert "付款方" in looked(ask, "一共多少钱？", {"query": "费用清单"}, {})[1]


@pytest.mark.parametrize("question, books, on_paper", [
    ("借款合同约定的借款金额和年利率是多少？", False, True), ("收据的见证人是谁？收据编号是多少？", False, True), ("还款期限延期到哪一天？", False, False),
    ("合同约定的付款方式是什么？", False, True), ("合同款付了多少？", True, True), ("催告函里说的欠款，对方付了吗？", True, True),
    ("他一共转出去多少钱？", True, False), ("合同和流水的金额一致吗？", True, True), ("笔录里怎么说钱的？", False, True)])
def test_what_a_question_asks_of(question, books, on_paper):
    assert (canvas_claims.asks_books(question), canvas_claims.asks_papers(question)) == (books, on_paper)


def test_the_half_of_a_question_that_was_not_searched_for_is_answered_too(ask, filed):  # noqa: F811
    filed(RECORD, COSTS)
    _, said = looked(ask, "设备押金是多少钱？费用合计是多少？", {"query": "设备押金"})
    assert "3,000.00" in said and "9,750.50" in said and "8,000.00" not in said


def test_the_holders_of_the_case_s_own_accounts_are_no_strangers(ask, filed):  # noqa: F811
    asked, said = looked(ask, "你好")
    asked.facts.against, note = canvas_claims.TITLE, canvas_ahead.STRANGERS
    asked.facts.blocks.append(note), asked.facts.documents.append(note)
    canvas_ahead.settle(asked.case, asked.facts, None, None, None)
    assert note not in asked.facts.blocks and note not in asked.facts.documents


def test_a_case_without_papers_is_told_of_before_the_model(ask, filed, monkeypatch):  # noqa: F811
    cid, question = ask().case, "收据编号是多少？见证人是谁？"
    filed()
    assert canvas_claims.nothing_there(cid, question) == papers.EMPTY
    for other in ("你好", "他一共转出去多少钱？", "合同款付了多少？", "帮我起草一份借款合同", "这份收据的编号是多少？", "收据.pdf 的编号是多少？", "收据在流水里对应哪一笔？"):
        assert canvas_claims.nothing_there(cid, other) == "", other
    filed(COSTS)
    assert canvas_claims.nothing_there(cid, question) == ""

    def broken(case):
        raise lookup.Unavailable("x")
    monkeypatch.setattr(lookup, "bind", broken)
    assert canvas_claims.nothing_there(cid, question) == ""


def test_an_answer_on_record_is_never_quoted_without_its_question_nor_the_other_way_round(ask, filed):  # noqa: F811
    # The two stand in different pieces of the document, the pieces overlap, and the same answer is given twice.
    filed(["笔录\n问：是否认识合成丁？\n答：是。\n问：是否认识合成乙商贸？\n答：是。\n问：合成丁借款多少？", "\n问：合成丁借款多少？\n答：借了 8,000.00 元。\n已经还清。"])
    text = ask().tools["library_search"].run({"query": "合成丁借款"})[0]
    assert "> 问：合成丁借款多少？\n>\n> 答：借了 8,000.00 元。\n>\n> 已经还清。" in text
    text = ask().tools["library_search"].run({"query": "合成乙商贸"})[0]
    assert "> 问：是否认识合成乙商贸？\n>\n> 答：是。" in text
    assert papers._clauses("问：退了吗？答：退了。问：多少？答：600 元。") == ["问：退了吗？\n答：退了。", "问：多少？\n答：600 元。"]
    assert papers._clauses("询问：无\n附件A：清单\n金额 1 元；共 2 份。") == ["询问：无", "附件A：清单", "金额 1 元；", "共 2 份。"]


@pytest.mark.parametrize("text, told", [
    ("甲某付给乙某 3 元", ("甲某", "乙某")), ("甲某向乙某出借 3 元", ("甲某", "乙某")), ("甲某向乙某借了 3 元", ("乙某", "甲某")),
    ("甲某收到乙某归还的 3 元", ("乙某", "甲某")), ("今收到乙某交来 3 元", ("乙某", None)), ("甲某退过 3 元", ("甲某", None)),
    ("甲某收到 3 元", (None, "甲某")), ("甲某从乙某处借 3 元", ("乙某", "甲某")), ("甲某和乙某是朋友", None), ("甲某付给乙某，乙某付给甲某", None),
    ("甲某给乙某转了 3 元", ("甲某", "乙某"))])
def test_who_a_sentence_says_paid(text, told):
    assert canvas_claims._direction(text, {"甲某", "乙某"}) == told


def test_what_was_only_asked_is_no_statement():
    yes = canvas_claims._amounts
    assert yes("问：是不是退了 600.00 元？\n答：是的。") == {(Decimal("600.00"), "CNY"): False}
    assert not yes("问：是不是退了 600.00 元？\n答：不是。") and not yes("问：退了 600.00 元？\n答：记不清了。")
    assert yes("问：是不是退了 600.00 元？\n答：不对，退了 500.00 元。") == {(Decimal("500.00"), "CNY"): False}
