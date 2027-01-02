"""Questions that set the books against the case's own documents. Synthetic."""
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import canvas_answer, canvas_library
from app.services.knowledge import library, lookup, materials
from tests.test_canvas_flows import OWN, ask  # noqa: F401  the synthetic books

HEAD = "甲方（买方）：合成甲\n乙方（卖方）：合成丙物流\n合同编号：QH-HT-21。"
PRICE = "第三条 本合同价款为人民币 50,000.00 元。"
ASKED = "合成甲一共转给合成丙物流多少钱？和合同 QH-HT-21 约定的价款一致吗？"


@pytest.fixture
def filed(monkeypatch):
    """The published edition's documents, as the reader hands them over."""
    grant = SimpleNamespace(root=Path("root"), head="edition")

    def put(*documents, scans=False, names=()):
        view = {"documents": [{"id": str(n), "name": names[n - 1] if names else f"资料{n}.docx", "scans": {"0": "x"} if scans else {}, "chunks": [
            {"id": f"{n}-{at}", "content": text, "chunk_index": at} for at, text in enumerate(chunks)]}
            for n, chunks in enumerate(documents, 1)], "pages": []}
        monkeypatch.setattr(lookup, "bind", lambda case: grant)
        monkeypatch.setattr(library, "snapshot", lambda root, head: view)
        monkeypatch.setattr(materials, "lost", lambda folder, documents: set())
        monkeypatch.setattr(lookup, "search", lambda case, query, limit, binding: [
            {"document": doc["id"], "text": chunk["content"]} for doc in view["documents"] for chunk in doc["chunks"]
            if any(word in chunk["content"] for word in query.split())][:limit])
    return put


def _asked(ask, question=ASKED, query="QH-HT-21 价款", **given):  # noqa: F811
    asked = ask()
    asked.facts.question = question
    asked(**(given or {"payer": "本方", "payee": "合成丙物流"}))
    text = asked.tools["library_search"].run({"query": query})[0]
    return asked, text


def _paid(ask):  # noqa: F811
    asked = ask()
    asked(payer="本方", payee="合成丙物流")
    return asked.facts.paid["合成甲", "合成丙物流"][0].amount


def test_the_program_quotes_both_sides_and_sets_the_numbers_side_by_side(ask, filed):  # noqa: F811
    paid = _paid(ask)
    filed([HEAD, PRICE], ["合同编号 QH-HT-22，合同价款为人民币 9.00 元。"])
    asked, text = _asked(ask)
    assert PRICE in text and "9.00" not in text
    said = asked.answer("流水与合同一致。合同约定 1.00 元。")
    assert PRICE in said and "1.00 元" not in said and "一致" not in said
    assert f"流水里 合成甲 付给 合成丙物流 合计 CNY {paid:,.2f}（3 笔），比合同价款少 CNY {50000 - paid:,.2f}，**两数不相等**" in said
    filed([HEAD, f"本合同价款为人民币 {paid:,.2f} 元。逾期交货的，每日支付违约金 20.00 元，超过三十日可解除合同。"])
    said = _asked(ask)[0].answer("")
    assert "**两数相等**" in said and "还写有" not in said


@pytest.mark.parametrize("more, hint", [
    ("第一期价款 8,000 元，第二期款项 9,000 元。", None), ("双方同意将上述金额改为 7,000 元。", "改为、别的金额"), ("本合同已作废。", "作废"),
    ("优惠后按九折结算。", "优惠、折、结算"), ("本合同自始无效。", "无效"), ("双方协商后只付 7,000 元。", "协商、别的金额"), ("价格下调 1,000 元。", "下调、别的金额"),
    ("税费另计。", "另计"), ("仅为草稿。", "草稿"), ("乙方应于三日内向甲方交付货物。", "")])
def test_what_may_change_the_price_is_pointed_to(ask, filed, more, hint):  # noqa: F811
    """Only the two numbers are compared. No wording of a contract makes them one and the same money."""
    filed([HEAD, PRICE, more])
    said = _asked(ask)[0].answer("")
    assert "一致" not in said
    if hint is None:
        assert "没有比对合同" in said
    else:
        assert "**两数不相等**" in said and "是不是同一笔款请看合同原文" in said and (f"还写有“{hint}”" in said if hint else "还写有" not in said)


@pytest.mark.parametrize("documents, scans", [
    ([[HEAD, PRICE], [HEAD, "本合同价款为人民币 60,000.00 元。"]], False),
    ([[HEAD, PRICE, "合同价款变更为人民币 60,000.00 元。"]], False),
    ([[HEAD, PRICE, "另有合同 QH-HT-22。"]], False), ([[HEAD, PRICE]], True),
    ([[HEAD, "合同价款暂定为人民币 50,000.00 元。"]], False), ([[HEAD, "合同价款为 50,000.00。"]], False),
    ([[HEAD, "本合同价款为人民币 50,000.00 元。", "本合同总价为人民币陆万元整。"]], False),
    ([["合同编号：QH-HT-21。", PRICE]], False), ([["合同编号：QH-HT-210，合成丙物流。", PRICE]], False),
    ([["甲方：合成甲\n乙方：合成丙物流上海分公司\n合同编号：QH-HT-21。", PRICE]], False)])
def test_nothing_is_set_side_by_side_where_the_price_or_its_owner_is_open(ask, filed, documents, scans):  # noqa: F811
    filed(*documents, scans=scans)
    asked, _ = _asked(ask)
    said = asked.answer("金额一致。")
    assert "一致" not in said and "两数" not in said and ("没有比对合同" in said or "没有出现 QH-HT-21" in said) and "| 付款方 | 收款方 |" in said
    assert not scans or "图像识别稿" in said


def test_a_sum_in_another_currency_or_with_something_left_out_is_not_compared(ask, filed):  # noqa: F811
    filed([HEAD, "合同价款为 50,000.00 美元。"])
    assert "币种不同" in _asked(ask)[0].answer("")
    filed([HEAD, PRICE])
    asked, _ = _asked(ask)
    asked.facts.paid["合成甲", "合成丙物流"] = [None]
    assert "合计还不确定" in asked.answer("") and "两数" not in asked.answer("")


def test_a_narrowed_sum_is_not_compared(ask, filed):  # noqa: F811
    filed([HEAD, PRICE])
    for given in ({"at_least": "2"}, {"payer": OWN[0]}):
        asked, _ = _asked(ask, **{"payer": "本方", "payee": "合成丙物流", **given})
        said = asked.answer("")
        assert "4,731.25" in said and "两数" not in said and "不是双方之间全部往来的合计" in said


def test_a_document_cannot_put_a_picture_or_link_on_the_page(ask, filed):  # noqa: F811
    filed([HEAD, "价款见 ![图](http://example.invalid/x) 与 <img src=x>。\n![a]\n[a]: http://example.invalid/y"])
    said = _asked(ask)[0].answer("")
    assert "](" not in said.replace("](ftrow:", "") and "<img" not in said and "![" not in said and "]:" not in said


def test_words_without_a_number_and_what_is_not_there(ask, filed):  # noqa: F811
    filed(["交货地点为合成市一号库。验收后付款。"])
    asked, text = _asked(ask, "合同约定在哪里交货？", "交货地点")
    assert "> 交货地点为合成市一号库。" in text and "验收" not in text
    assert "没有查到“付息”" in _asked(ask, "合同怎么约定付息？", "付息")[1]
    asked, text = _asked(ask)
    assert "没有出现 QH-HT-21" in text
    # Other words for the same thing do not send the model round again.
    assert "不要再换词查" in asked.tools["library_search"].run({"query": "协议"})[0]
    assert asked.answer("").count("没有出现 QH-HT-21") == 1


def test_the_same_passages_found_twice_are_shown_once(ask, filed):  # noqa: F811
    filed([HEAD, PRICE, "第四条 交货地点为合成市一号库。"])
    asked, _ = _asked(ask)
    asked.tools["library_search"].run({"query": "QH-HT-21 交货地点"})
    assert asked.answer("").count(PRICE) == 1 and "一号库" in asked.answer("")


def test_a_base_that_is_missing_or_unreadable_is_said(ask, monkeypatch):  # noqa: F811
    monkeypatch.setattr(lookup, "bind", lambda case: None)
    assert "还没有资料" in _asked(ask)[1]

    def broken(case):
        raise lookup.Unavailable("x")
    monkeypatch.setattr(lookup, "bind", broken)
    asked, text = _asked(ask)

    def damaged(root, head):
        raise ValueError
    monkeypatch.setattr(lookup, "bind", lambda case: SimpleNamespace(root=Path("root"), head="edition"))
    monkeypatch.setattr(library, "snapshot", damaged)
    assert "现在读不了" in _asked(ask)[1]
    assert "现在读不了" in text and "| 付款方 | 收款方 |" in asked.answer("")


def test_a_library_waiting_for_another_case_says_so(ask, monkeypatch):  # noqa: F811
    def refused(case):
        raise lookup.Unavailable("Case binding changed")
    monkeypatch.setattr(lookup, "bind", refused)

    class Owner:  # The registry holds weak references, which a plain namespace does not allow.
        task, active = {"busy": True, "case": {"id": "another"}}, {"case": {"id": "another"}}
    owner = Owner()
    monkeypatch.setitem(lookup.owners, lookup.paths.knowledge_root(), owner)
    assert "正在整理另一案件的资料" in _asked(ask)[1]
    # A question in another case holds nothing up, and this case's own task is no other case's.
    for task in ({"busy": True, "home_id": "q", "case": {"id": "another"}}, {"busy": False}):
        owner.task = task
        assert "现在读不了" in _asked(ask)[1] and "另一案件" not in _asked(ask)[1]
    owner.task = {"busy": True, "case": {"id": "1"}}
    assert not lookup.busy_elsewhere(1)


def test_a_question_on_both_is_not_ended_with_one(ask, filed):  # noqa: F811
    from app.services import canvas_answer
    filed([HEAD, PRICE])
    asked = ask()
    asked.facts.question = ASKED
    asked(payer="本方", payee="合成丙物流")
    assert "case_library_search" in canvas_answer.again(asked.facts, "一共转了一些。")
    asked = ask()
    asked.facts.question = ASKED
    asked.tools["library_search"].run({"query": "QH-HT-21"})
    assert "case_db_summary" in canvas_answer.again(asked.facts, "约定了价款。")


def test_a_contract_asked_for_and_never_read_is_said(ask):  # noqa: F811
    asked = ask()
    asked.facts.question = ASKED
    asked(payer="本方", payee="合成丙物流")
    assert "合同等资料这次没有查" in asked.answer("")


def test_numbers_are_read_whole():
    assert canvas_library.numbers("合同QH-HT-21约定，qh-ht-210、2026-03-01") == ["QH-HT-21", "QH-HT-210"]


MISSING = "合同 QH-HT-99 约定的价款是多少，实际付了多少？"


@pytest.mark.parametrize("empty", [False, True])
def test_a_contract_that_is_not_there_is_not_made_up_from_the_whole_case(ask, filed, monkeypatch, empty):  # noqa: F811
    filed([HEAD, PRICE])
    if empty:
        monkeypatch.setattr(lookup, "bind", lambda case: None)
    asked = ask()
    asked.facts.question = MISSING
    text = asked.tools["library_search"].run({"query": "QH-HT-99 价款"})[0]
    assert "没点名就直接结束" in text and "直接结束" in canvas_answer.again(asked.facts, "[[R1]]")
    assert "没有找到写有 QH-HT-99 的合同，这份合同实际付了多少没有核对。" in asked.answer("")
    asked()
    assert "以上流水没有和这份合同核对。" in asked.answer("")


def test_a_party_named_beside_a_missing_contract_is_still_looked_up(ask, filed):  # noqa: F811
    filed([HEAD, PRICE])
    for question, query, told in ((ASKED.replace("21", "99"), "QH-HT-99 价款", True), ("合成甲实际付给合成丙物流多少？合同约定多少？", "HT-001 价款", False)):
        asked = ask()
        asked.facts.question = question
        asked.tools["library_search"].run({"query": query})
        assert "查流水" in canvas_answer.again(asked.facts, "[[R1]]")
        asked(payer="本方", payee="合成丙物流")
        assert "4,731.25" in asked.answer("") and ("没有找到写有 QH-HT-99 的合同" in asked.answer("")) is told


@pytest.mark.parametrize("question", ["SYN-0009 这笔是谁付给谁，付了多少钱？", "流水号 SYN-0009 那笔付了多少钱？"])
def test_the_number_of_a_payment_is_no_contract(ask, filed, monkeypatch, question):  # noqa: F811
    filed([HEAD, PRICE])
    asked = ask()
    asked.facts.question = question
    assert "SYN0009" in asked(trade_no="SYN0009")
    asked.facts.trades = {"SYN-0009"}  # As a book that writes its numbers with a dash gives it.
    assert canvas_answer.again(asked.facts, "[[R1]]") is None
    asked.tools["library_search"].run({"query": "SYN-0009"})
    assert "没有找到写有" not in asked.answer("") and "这次没有查" not in asked.answer("")


@pytest.mark.parametrize("aside", ["hidden", "remark"])
def test_a_price_in_a_comment_or_hidden_text_leaves_the_comparison_open(ask, filed, aside):  # noqa: F811
    paid = _paid(ask)
    filed([HEAD, f"本合同价款为人民币 {paid:,.2f} 元。"])
    document = library.snapshot("root", "edition")["documents"][0]
    document["locations"] = [{"where": "正文 · 第 1 段", "text": f"本合同价款为人民币 {paid:,.2f} 元。"},
                             {"where": "批注 1 · 第 1 段", "text": "请核对日期", "aside": aside}]
    assert "**两数相等**" in _asked(ask)[0].answer("")
    document["locations"][1]["text"] = "合同价款另为人民币 60,000.00 元。"
    said = _asked(ask)[0].answer("")
    assert "相等" not in said and "批注或隐藏的内容里可能另有价款" in said


def test_a_price_whose_figure_is_in_a_hidden_column_leaves_the_comparison_open(ask, filed):  # noqa: F811
    row = "A2　合同总价 | B2　人民币 50,000.00 元"
    filed([HEAD, row])
    assert "50,000.00" in _asked(ask)[0].answer("")
    at = row.index("人民币")
    library.snapshot("root", "edition")["documents"][0]["locations"] = [
        {"where": "表1 · 第 2 行（隐藏列 B）", "text": row, "veiled": [[at, len(row)]]}]
    assert "批注或隐藏的内容里可能另有价款" in _asked(ask)[0].answer("")


@pytest.mark.parametrize("lost", [("2",), ("1", "2")])
def test_a_damaged_original_is_neither_absent_nor_left_out_of_the_price(ask, filed, monkeypatch, lost):  # noqa: F811
    paid = _paid(ask)
    price = f"本合同价款为人民币 {paid:,.2f} 元。"
    filed([HEAD, price], [HEAD, "合同价款为人民币 900.00 元。"])
    monkeypatch.setattr(materials, "lost", lambda folder, documents: {*lost})
    monkeypatch.setattr(lookup, "search", lambda case, query, limit, binding: [
        {"document": "2", "text": "", "unavailable": True}])
    asked, text = _asked(ask)
    said = asked.answer("")
    known = canvas_library.documents("7")
    ahead = SimpleNamespace(question=ASKED, read=set(), files=[], own=["合成甲"], used=False, blocks=[], documents=[], agreed=None, absent=set())
    canvas_library.ahead("7", known, ahead, ["QH-HT-21"], [], [], ["合成丙物流"])
    for shown in (text, said, ahead.blocks[0]):
        assert "资料2.docx》" in shown and "已损坏或缺失" in shown
        assert "900.00" not in shown and "两数" not in shown
        assert "本案知识库里没有" not in shown and "没有找到写有" not in shown
    assert not ahead.absent and not asked.facts.absent
    assert (price in text) is (lost == ("2",))
    # Words that only the readable part was searched for.
    said = _asked(ask, "合同里的担保人是谁？", "担保人")[1]
    assert "读得到的资料里没有查到" in said and "已损坏或缺失" in said
