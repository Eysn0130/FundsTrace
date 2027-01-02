"""What the case's papers say was paid, beside what the books have. Synthetic."""
import pytest

from app.services import canvas_ahead, canvas_answer, canvas_claims, canvas_library as papers, case_database_review as review
from app.services.knowledge import library, lookup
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
    assert "**数字不同**，是不是同一笔请看原文" in line and said.startswith("**资料与流水对照**")
    # Each with its source: the passage, and the record with its place in the original.
    assert "> 答：合成戊咨询说付了 600.00 元。" in said and "ftrow:" in said and "2026-01-28 11:11:11" in said
    assert "退过一次" not in line and "| 合成丁 |" not in said


def test_a_match_is_stated_too(ask, filed):  # noqa: F811
    filed(RECORD)
    _, said = looked(ask, "询问笔录里说合成丁退回多少钱？流水里能查到吗？")
    line = next(one for one in said.splitlines() if one.startswith("- 资料"))
    # The answer leaves out whom he paid: the numbers are the same, and whether the payment is, is for the person to say.
    assert "写的是 CNY 8,000.00" in line and "数字相同，是不是同一笔请看原文" in line
    assert "日期不同" not in line and "USD 700.00" in line
    assert "> 问：合成丁是否退回过款项？\n>\n> 答：退过一次，金额是 8,000.00 元" in said
    assert "合成戊咨询" not in said.split("**资料《")[0] and "金额等于 600" not in said


def test_the_day_may_differ_where_the_amount_does_not(ask, filed):  # noqa: F811
    filed([RECORD[0].replace("2026-03-19", "2026-03-12")])
    assert "**日期不同**：资料写的是 2026-03-12，流水是 2026-03-19" in looked(ask, "笔录里说合成丁退回多少钱？流水里能查到吗？")[1]


@pytest.mark.parametrize("answer, said", [
    ("合成丙物流退给我 300.00 元。", "没有查到 合成丙物流 付给 本方 的流水"), ("合成丙物流没有退过 300.00 元。", "没有付、没有退或尚欠"), ("不记得了。", "没有找到写明 合成丙物流 这笔钱金额")])
def test_a_value_missing_on_either_side_is_said(ask, filed, answer, said):  # noqa: F811
    filed(["询问笔录\n问：合成丙物流退过钱吗？\n答：" + answer])
    shown = looked(ask, "合成丙物流说退了多少钱？流水里实际是多少？", {"payer": "合成丙物流"})[1]
    assert said in shown and "数字相同" not in shown and "数字不同" not in shown


def test_one_of_several_payments_may_be_the_one_meant(ask, filed):  # noqa: F811
    filed(["询问笔录\n问：合成甲付给合成丙物流多少钱？\n答：付了 990.00 元。"])
    said = looked(ask, "笔录里说合成甲付给合成丙物流多少钱？流水里实际多少？")[1]
    assert "**数字不同**" in said and "其中有 1 笔正好是这个数（2026-03-01 10:10:10）" in said


def test_two_papers_that_differ_are_both_given(ask, filed):  # noqa: F811
    filed(RECORD, ["情况说明\n合成戊咨询付给合成甲 8,000.00 元。"])
    said = looked(ask, "合成戊咨询说付给合成甲多少钱？流水里实际是多少？")[1]
    assert "资料1.docx》写的是 CNY 600.00" in said and "资料2.docx》写的是 CNY 8,000.00" in said
    assert said.count("**数字不同**") == 1 and said.count("数字相同") == 1


@pytest.mark.parametrize("readable, wanted", [
    (RECORD, "资料1.docx》写的是 CNY 600.00"), (["情况说明\n合成戊咨询给合成甲的钱有 600.00 元。"], "没有和流水比对"), (COSTS, "没有找到写明 合成戊咨询")])
def test_a_comparison_says_which_paper_could_not_be_read(ask, filed, monkeypatch, readable, wanted):  # noqa: F811
    filed(readable, ["情况说明\n合成戊咨询付给合成甲 8,000.00 元。"])
    monkeypatch.setattr(papers.materials, "lost", lambda folder, documents: {"2"})
    said = looked(ask, "合成戊咨询说付给合成甲多少钱？流水里实际是多少？", {"payer": "合成戊咨询"})[1]
    assert wanted in said and "已损坏或缺失" in said and "资料2.docx》写的是" not in said
    assert said.count("资料《资料2.docx》的原件已损坏或缺失") <= 1


def test_the_sides_of_a_contract_are_read_by_their_names(ask, filed):  # noqa: F811
    filed(["借款合同\n出借人（甲方）：合成甲　　借款人（乙方）：合成丁\n第一条 甲方向乙方出借人民币 9,000.00 元。\n逾期的，每日支付违约金 20.00 元。"])
    said = looked(ask, "借款合同写的借款是多少，合成甲实际付给合成丁多少钱？")[1]
    line = next(one for one in said.splitlines() if one.startswith("- 资料"))
    assert "9,000.00" in line and "合成甲 付给 合成丁" in line and "**数字不同**" in line and "20.00" not in line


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
    for other in ("你好", "他一共转出去多少钱？", "合同款付了多少？", "帮我起草一份借款合同", "这份收据的编号是多少？", "收据.pdf 的编号是多少？", "收据在流水里对应哪一笔？", "合成丁的余额是多少？合同里怎么写的？", "笔录里提到的合成丁取现多少？", "合同签了以后资金去向是哪里？", "合同价款结清了吗？",
                  "借款合同一般包括哪些条款？", "以下是一份协议的内容：甲方出资。请总结要点。", "合同里怎么写的？合成丁呢？",
                  "把合同里的甲方改成合成甲", "把借款合同转成 PDF", "把合同编号导出成 Excel",
                  "把借款合同里的日期改一下", "给借款合同加一条保密条款", "帮我改一下借款合同", "把借款合同里的甲方换成合成甲", "合并合同和协议", "能更新合同里的日期吗？"):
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
    ("甲某收到 3 元", (None, "甲某")), ("甲某从乙某处借 3 元", ("乙某", "甲某")), ("甲某和乙某是朋友", None), ("甲某付给乙某，乙某付给甲某", ()),
    ("甲某给乙某转了 3 元", ("甲某", "乙某")), ("甲某付3元给乙某", ("甲某", "乙某")),
    # The word for a debt is no word for lending.
    ("甲某向乙某归还借款 3 元", ("甲某", "乙某")), ("甲某向乙某支付借款 3 元", ("甲某", "乙某")), ("甲某向乙某还借款 3 元", ("甲某", "乙某")),
    ("甲某向乙某退还收取的定金 3 元", ("甲某", "乙某")),
    # Whoever tells of a payment did not make it.
    ("甲某还说乙某退了 3 元", ("乙某", None)), ("甲某说付了 3 元", ("甲某", None)), ("甲某转述乙某 3 元", None), ("甲某打电话给乙某", None), ("甲某汇报乙某", None),
    ("甲某要求乙某退还甲某 3 元", ("乙某", "甲某")),
    # Someone the books do not know is never taken for one they do.
    *((text, ()) for text in ("甲某退给赵某某 3 元", "甲某付给钱某某 3 元", "甲某付给万某 3 元", "甲某退还赵某某 3 元", "甲某向赵某付了 3 元", "甲某说赵某退了 3 元",
                              "甲某和乙某一起付给孙某某 3 元", "甲某替乙某还了 3 元", "甲某转给乙某的朋友 3 元", "付给赵某 3 元"))])
def test_who_a_sentence_says_paid(text, told):
    assert canvas_claims._direction(text, {"甲某", "乙某"}) == told


@pytest.mark.parametrize("text, told", [
    ("甲某付给乙某 9,999.00 元。后来乙某向甲某转了 700.00 元。", [("甲某", "乙某", "9999.00", ""), ("乙某", "甲某", "700.00", "")]),
    ("乙某退了 8,000.00 元。丙某付了 300.00 元。", [("乙某", None, "8000.00", "part"), (None, None, "300.00", "part")]),
    ("问：乙某退给甲某多少？\n答：退了 8,000.00 元。\n设备押金 3,000.00 元", [("乙某", "甲某", "8000.00", "beside")]),
    ("问：乙某退给甲某多少？\n答：我给了他 300.00 元。", [(None, None, "300.00", "part")]),
    ("问：是不是乙某退了 8,000.00 元？\n答：对这件事我不清楚。", [(None, None, "8000.00", "beside")]), ("问：是不是乙某退了 8,000.00 元？\n答：对方记不清了。", [(None, None, "8000.00", "beside")]),
    ("问：乙某没有退 8,000.00 元，是吗？\n答：是的。", [(None, None, "8000.00", "")]), ("问：乙某有没有退 8,000.00 元？\n答：是的。", [("乙某", None, "8000.00", "")]),
    ("问：乙某应不应该退 8,000.00 元？\n答：是的。", [(None, None, "8000.00", "")]),
    ("乙某拒绝退给甲某 8,000.00 元", [("乙某", "甲某", "8000.00", "denied")]), ("乙某答应退给甲某 8,000.00 元", [("乙某", "甲某", "8000.00", "owed")]),
    ("乙某应退还甲某，金额 8,000.00 元", [("乙某", "甲某", "8000.00", "owed")]), ("没多久乙某就退了 8,000.00 元", [("乙某", None, "8000.00", "")]),
    ("乙某大概退了 8,000.00 元", [("乙某", None, "8000.00", "unsure")]), ("乙某退了1万5千元", []), ("合同总价 50,000.00 元", [])])
def test_what_a_passage_says_was_paid(text, told):
    found = canvas_claims._statements(text, {"甲某", "乙某"})
    assert [(*(way or (None, None)), str(amount[0]), state) for way, amount, state, _ in found] == told


@pytest.mark.parametrize("answer, wanted", [
    ("合成丁退给赵某某 8,000.00 元。", "看不出是谁付给谁"), ("合成甲和合成丁一起付给孙某某 8,000.00 元。", "看不出是谁付给谁"), ("合成丁退了八千元。", "写法没有读出"),
    ("合成丁拒绝退给合成甲 8,000.00 元。", "没有付、没有退或尚欠"), ("合成丁答应退给合成甲 8,000.00 元。", "没有说已经付了"), ("合成丁大概退了 8,000.00 元。", "说得不确定")])
def test_what_is_no_plain_statement_gets_no_verdict(ask, filed, answer, wanted):  # noqa: F811
    filed(["询问笔录\n问：后来呢？\n答：" + answer])
    against = looked(ask, "笔录里说合成丁退了多少钱？流水里实际是多少？")[0].facts.against
    assert wanted in against and "数字相同" not in against and "数字不同" not in against


def test_a_scanned_paper_gets_no_verdict(ask, filed):  # noqa: F811
    filed(["询问笔录\n问：退过吗？\n答：合成丁退给合成甲 600.00 元。"], scans=True)
    against = looked(ask, "笔录里说合成丁退了多少钱？流水里实际是多少？")[0].facts.against
    assert "图像识别稿" in against and "600.00" in against and "数字相同" not in against and "数字不同" not in against


def test_an_amount_in_a_comment_or_a_hidden_cell_gets_no_verdict(ask, filed):  # noqa: F811
    said = "合成丁退给合成甲 600.00 元。"
    filed(["情况说明\n" + said])
    document = library.snapshot("root", "edition")["documents"][0]
    asks = "情况说明里说合成丁退了多少钱？流水里实际是多少？"
    for rows, open_ in (([{"text": said}], False), ([{"text": said, "aside": "remark"}], True), ([{"text": said, "veiled": [[7, len(said)]]}], True)):
        document["locations"] = rows
        against = looked(ask, asks)[0].facts.against
        assert ("批注或隐藏" in against, "数字不同" in against) == (open_, not open_)


def test_payments_of_a_party_the_question_names_are_kept_and_others_are_told_of(ask, filed):  # noqa: F811
    filed(COSTS)
    said = looked(ask, "费用清单里设备押金是多少？合成丁呢？", {"query": "设备押金"}, {"party": "合成丁"})[1]
    assert "3,000.00" in said and "| 合成丁 |" in said
    said = looked(ask, "设备押金是多少钱？", {"query": "设备押金"}, {"party": "合成丁"})[1]
    assert "付款方" not in said and "没有列出" in said


@pytest.mark.parametrize("text", [
    "问：乙某应付给甲某多少钱？\n答：8,000.00 元。", "问：乙某没有付给甲某多少钱？\n答：8,000.00 元。", "问：乙某付给甲某多少钱？\n答：一共 8,000.00 元。都没有付。",
    "问：乙某付给甲某多少钱？\n答：8,000.00 元。不过是钱某付的。", *(f"乙某{one}。" for one in (
        "转给甲某 8,000.00 元，但转账失败", "付给甲某 8,000.00 元一事不属实", "付给甲某 8,000.00 元纯属虚构", "付给甲某妻子 8,000.00 元", "付给甲某不到 8,000.00 元",
        "付给甲某超过 8,000.00 元", "付给甲某至少 8,000.00 元", "付给甲某 8,000.00 元以上", "退还甲某 8,000.00 元的设备", "打给甲某 8,000.00 元的借条", "付给甲某 8,000.00 台币",
        "付给甲某 8,000.00 元港币", "付给甲某 -8,000.00 元", "退了 8,000.00 元到钱某账户")),
    "判令乙某返还甲某 8,000.00 元。", "钱某委托乙某付给甲某 8,000.00 元。", "钱某通过乙某付给甲某 8,000.00 元。", "今收到乙某付给钱某 8,000.00 元。"])
def test_words_that_are_not_understood_are_never_passed_over(text):
    found = canvas_claims._statements(text, {"甲某", "乙某"})
    assert found and all(way is None or state not in ("", "beside") for way, _, state, _ in found)


@pytest.mark.parametrize("text", [
    "乙某于2026年3月19日通过银行转账付给甲某 8,000.00 元。", "2026年3月19日，乙某向甲某转账人民币 8,000.00 元。", "甲某收到乙某退回的 8,000.00 元。", "乙某已将 8,000.00 元退还甲某。",
    "乙某把 8,000.00 元还给了甲某。", "乙某向甲某支付货款 8,000.00 元。", "乙某共向甲某转账两次，合计 8,000.00 元。", "问：乙某是否退过甲某钱？\n答：退过一次，金额是 8,000.00 元，日期为 2026-03-12。",
    "乙某向甲某归还人民币 8,000.00 元（大写：捌仟元整）。"])
def test_common_plain_statements_are_read(text):
    (way, amount, state, _), = canvas_claims._statements(text, {"甲某", "乙某"})
    assert (way, str(amount[0]), state) == (("乙某", "甲某"), "8000.00", "")


def test_who_is_named_on_a_receipt_is_heard(ask, filed):  # noqa: F811
    filed(["收条\n今收到合成丁 8,000.00 元。\n收款人：钱某"])
    against = looked(ask, "收条里说合成丁付了多少钱？流水里实际是多少？")[0].facts.against
    assert "8,000.00" in against and "数字相同" not in against and "数字不同" not in against


@pytest.mark.parametrize("text", ["乙某" + "先后" * 40 + "某", "乙某" + "需要" * 40 + "某", "乙某" + "通过本人的银行卡转账" * 40 + "某", "大概共计一共" * 60 + "某 8,000.00 元", "乙某" + "转账" * 100, "乙某" + "2026-03-01 8,000.00 " * 40])
def test_odd_text_takes_no_time(text):
    from time import perf_counter
    began = perf_counter()
    canvas_claims._statements(text, {"甲某", "乙某"})
    assert perf_counter() - began < 2


def test_work_on_a_file_brings_no_payments(ask):  # noqa: F811
    asked = ask()
    asked()
    asked.facts.question = "把工作说明这个 Word 文件转成 PDF"
    said = canvas_answer.answer(asked.facts, "已转换：工作说明.pdf", True)
    assert "工作说明.pdf" in said and "付款方" not in said
    for question in ("把付给合成丙物流的流水导出成 Excel", "合成丁一共付了多少？再转成 PDF", "统计每月支出并保存为 Excel"):
        asked.facts.question = question
        assert "付款方" in canvas_answer.answer(asked.facts, "好了", True), question


def test_rows_of_a_free_query_are_left_out_like_any_other(ask, filed):  # noqa: F811
    filed(COSTS)
    asked, _ = looked(ask, "设备押金是多少钱？费用合计是多少？", {"query": "设备押金 费用合计"})
    from unittest.mock import patch
    with patch.object(canvas_answer.canvas_flows, "listing", lambda facts: "**查到的流水**\n\n| 日期 | 付款方 |"):
        said = canvas_answer.answer(asked.facts, "")
        assert "付款方" not in said and "没有列出：查到的流水" in said
        asked.facts.question = "合成丁付了多少？"
        assert "付款方" in canvas_answer.answer(asked.facts, "")


PAID = "合成丁付给合成甲 8,000.00 元。"


@pytest.mark.parametrize("paper, question", [
    ("询问笔录\n被询问人：钱某\n问：合成丁退了多少钱？\n答：退了 8,000.00 元。", "笔录里说合成丁退了多少钱？流水里实际是多少？"),
    ("询问笔录\n被询问人：钱某\n问：往来情况？\n答：合成丁退给我 8,000.00 元。", "笔录里说合成丁退了多少钱？流水里实际是多少？"),
    ("情况说明\n钱某是经办人。\n他收到合成丁 8,000.00 元。", "资料里写合成丁付给合成甲多少钱？流水里实际是多少？"),
    ("收条\n今收到合成丁 8,000.00 元。\n立据人：钱某", "收条里合成丁付了多少钱？流水里实际是多少？"),
    ("询问笔录\n问：合成丁付给合成甲过钱。你一个月工资多少？\n答：8,000.00 元。", "笔录里说合成丁付给合成甲多少钱？流水里实际是多少？"),
    ("询问笔录\n问：合成丁付给合成甲多少？是老李付的吗？\n答：8,000.00 元。", "笔录里说合成丁付给合成甲多少钱？流水里实际是多少？"),
    ("情况说明\n" + PAID + "\n上述款项实际由钱某支付。", "资料里写合成丁付给合成甲多少钱？流水里实际是多少？"),
    ("情况说明\n" + PAID + "\n有银行回单。\n经查该笔转账失败。", "资料里写合成丁付给合成甲多少钱？流水里实际是多少？"),
    ("以下说法经核实均不属实：\n" + PAID, "资料里写合成丁付给合成甲多少钱？流水里实际是多少？"),
    ("情况说明\n合成丁付给合成甲 8,000.00 元。两次。", "资料里写合成丁付给合成甲多少钱？流水里实际是多少？"),
    ("情况说明\n合成丁付给合成甲 8,000.00 元（大写：玖仟元整）。", "资料里写合成丁付给合成甲多少钱？流水里实际是多少？"),
    ("情况说明\n合成丁 2026 年 1 月付给合成甲 8,000.00 元。", "资料里写合成丁付给合成甲多少钱？流水里实际是多少？"),
    ("情况说明\n" + PAID, "资料里写合成丁 1 月付给合成甲多少钱？流水里 1 月实际付了多少？")])
def test_the_same_number_is_never_called_the_same_payment(ask, filed, paper, question):  # noqa: F811
    for one in (paper, paper.replace("8,000.00", "600.00")):
        filed([one])
        said = looked(ask, question)[0].facts.against
        assert ("8,000.00" if one == paper else "600.00") in said and "相等**" not in said and "比资料" not in said, said
        assert "请看原文" in said or "没有比对" in said or "没有判断" in said, said


def test_the_total_says_that_it_is_of_all_time(ask, filed):  # noqa: F811
    filed(["情况说明\n" + PAID])
    for asked in ("合成丁春节付给合成甲多少钱？流水里实际是多少？", "合成丁付给合成甲 8000.50 元，流水里对得上吗？"):
        assert "全部时间合计" in looked(ask, "资料里写" + asked)[0].facts.against


@pytest.mark.parametrize("question, only", [
    ("把这份 Word 转成 PDF", True), ("把 收据.docx 转成 PDF", True), ("合并这两个 PDF", True), ("把 借款合同.docx 转成 PDF", True), ("把收支明细导出成 Excel", False),
    ("按人合并金额", False), ("把退款导出为 Excel", False), ("把刚才的结果导出成 Excel", False), ("合并同一个人的账，算出总额", False), ("把每月总额存成 Excel", False)])
def test_work_on_a_file_is_told_from_the_books_as_a_file(ask, question, only):  # noqa: F811
    asked = ask()
    asked.facts.question = question
    asked(by="对方")
    said = canvas_answer.answer(asked.facts, "已保存。合计 1.00 元。", True)
    assert ("付款方" in said or "对方" in said.split("已保存")[0]) is not only
    assert not only or "没有列出，可以单独再问" in said


@pytest.mark.parametrize("question, only", [
    ("把大额的合并成一个 Excel", False), ("把 3 月的合并成一个 Excel 文件", False), ("把每个人的改成 Excel", False), ("把老李的合并到一个 Excel", False),
    ("把大额的合并成一张 Excel 表", False), ("把大额的合并成 1 个 Excel", False), ("把大额的合并成同一个 Excel", False), ("把大额的合并进 Excel", False), ("把大额的合并后放进一个 Excel", False),
    ("把大额的合并在一个 Excel 里", False), ("把大额的合并，给我一个 Excel", False), ("把大额的合并成 PDF 和 Excel", False), ("把大额的合并导出 Excel", False), ("把大额的合并做一个 Excel", False), ("把大额的合并 Excel 发我", False), ("把大额的拆分 3 个 Excel", False),
    ("大额的合并导出 Excel", False), ("合并一下这几个 PDF", True),
    ("合并这两个 PDF", True), ("把这两个 PDF 合并成一个 PDF", True), ("把附件压缩", True), ("压缩这个文件", True), ("把附件里的两张图片合并成 PDF", True)])
def test_the_file_that_is_made_is_not_the_one_changed(ask, question, only):  # noqa: F811
    asked = ask()
    asked.facts.question = question
    assert canvas_claims.file_work(asked.facts) is only


def test_the_most_of_a_contract_is_no_matter_of_the_books(ask, filed):  # noqa: F811
    for question in ("合同里最早的签订日期是哪天？", "违约金最多是多少？", "合同里设备押金最大是多少？"):
        assert not canvas_claims.asks_books(question)
    asked = ask()
    asked.facts.parties = {"合成丁"}
    asked.facts.documents = ["**资料《合同》**\n> 设备押金 3,000.00 元"]
    for question, left_out in (("合同里设备押金是多少？", True), ("合同里设备押金是多少？合成丁最早哪一天？", False), ("合同里设备押金是多少？最大的对家是谁？", False), ("合同里设备押金最大是多少？", True)):
        asked.facts.question = question
        assert bool(canvas_claims.unasked(asked.facts, "**查到的流水**")) is left_out, question


def test_work_done_without_a_closing_word_is_not_called_a_failed_look_at_the_books(ask):  # noqa: F811
    asked = ask()
    asked.facts.question = "把说明.docx 里的日期改成 2026-03-19"
    for text in ("", "[[R1]]"):
        said = canvas_answer.answer(asked.facts, text, True)
        assert said == canvas_answer.WORDLESS and "换个说法" not in said
    assert canvas_answer.answer(asked.facts, "") == canvas_answer.NOTHING
