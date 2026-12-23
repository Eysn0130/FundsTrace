"""Questions that set the books against the case's own documents. Synthetic."""
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from app.services import canvas_library
from app.services.knowledge import library, lookup
from tests.test_canvas_flows import ask  # noqa: F401  the synthetic books

HEAD = "甲方（买方）：合成甲\n乙方（卖方）：合成丙物流\n合同编号：QH-HT-21。"
PRICE = "第三条 本合同价款为人民币 50,000.00 元。"
ASKED = "合成甲一共转给合成丙物流多少钱？和合同 QH-HT-21 约定的价款一致吗？"


@pytest.fixture
def filed(monkeypatch):
    """The published edition's documents, as the reader hands them over."""
    grant = SimpleNamespace(root="root", head="edition")

    def put(*documents, scans=False):
        view = {"documents": [{"id": str(n), "name": f"资料{n}.docx", "scans": {"0": "x"} if scans else {}, "chunks": [
            {"id": f"{n}-{at}", "content": text, "chunk_index": at} for at, text in enumerate(chunks)]}
            for n, chunks in enumerate(documents, 1)], "pages": []}
        monkeypatch.setattr(lookup, "bind", lambda case: grant)
        monkeypatch.setattr(library, "snapshot", lambda root, head: view)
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


def test_the_program_quotes_both_sides_and_compares(ask, filed):  # noqa: F811
    paid = _paid(ask)
    filed([HEAD, PRICE], ["合同编号 QH-HT-22，合同价款为人民币 9.00 元。"])
    asked, text = _asked(ask)
    assert PRICE in text and "9.00" not in text
    said = asked.answer("流水与合同一致。合同约定 1.00 元。")
    assert PRICE in said and f"{paid:,.2f}" in said and "1.00 元" not in said and "流水与合同一致" not in said
    assert "金额不一致**，流水比约定" in said if paid != 50000 else "**金额一致**" in said
    filed([HEAD, f"本合同价款为人民币 {paid:,.2f} 元。"])
    assert "**金额一致**" in _asked(ask)[0].answer("")


@pytest.mark.parametrize("documents, scans", [
    ([[HEAD, PRICE], [HEAD, "本合同价款为人民币 60,000.00 元。"]], False),
    ([[HEAD, PRICE, "合同价款变更为人民币 60,000.00 元。"]], False),
    ([[HEAD, PRICE, "另有合同 QH-HT-22。"]], False), ([[HEAD, PRICE]], True),
    ([[HEAD, "合同价款暂定为人民币 50,000.00 元。"]], False), ([[HEAD, "合同价款为 50,000.00。"]], False),
    ([[HEAD, "合同价款为 50,000.00 美元。"]], False), ([[HEAD, PRICE, "本合同总价为人民币陆万元整。"]], False),
    ([[HEAD, PRICE, "第一期价款 8,000 元，第二期款项 9,000 元。"]], False), ([[HEAD, "价款为每月 50,000.00 元。"]], False),
    ([[HEAD, PRICE, "双方同意将上述金额改为 7,000 元。"]], False), ([[HEAD, PRICE, "本合同已作废。"]], False),
    ([[HEAD, PRICE, "优惠后按九折结算。"]], False),
    ([["甲方（买方）：合成丙物流\n乙方（卖方）：合成甲\n合同编号：QH-HT-21。", PRICE]], False),
    ([["合成甲与合成丙物流签订合同，合同编号：QH-HT-21。", PRICE]], False),
    ([["合同编号：QH-HT-21。", PRICE]], False), ([["合同编号：QH-HT-210，合成丙物流。", PRICE]], False)])
def test_nothing_is_concluded_where_the_price_or_its_owner_is_open(ask, filed, documents, scans):  # noqa: F811
    filed(*documents, scans=scans)
    asked, _ = _asked(ask)
    said = asked.answer("金额一致。")
    assert "一致" not in said and ("没有比对合同" in said or "没有出现 QH-HT-21" in said) and "| 付款方 | 收款方 |" in said
    assert not scans or "图像识别稿" in said


def test_a_narrowed_sum_is_not_compared(ask, filed):  # noqa: F811
    filed([HEAD, PRICE])
    asked, _ = _asked(ask, payer="本方", payee="合成丙物流", at_least=2)
    assert "一致" not in asked.answer("")


def test_a_sum_that_left_something_out_is_not_compared(ask, filed):  # noqa: F811
    filed([HEAD, PRICE])
    asked, _ = _asked(ask)
    assert "一致" in asked.answer("")
    asked.facts.paid["合成甲", "合成丙物流"] = [None]
    assert "合计还不确定" in asked.answer("") and "一致" not in asked.answer("")


@pytest.mark.parametrize("head, pays", [
    ("甲方（买方）：合成甲\n乙方（卖方）：合成丙物流", True), ("买方：合成甲\n卖方：合成丙物流", True), ("合成甲（以下简称买方）与合成丙物流", True),
    ("甲方：合成甲\n乙方：合成丙物流\n甲方应于收货后向乙方一次付清。", True), ("甲方：合成甲\n乙方：合成丙物流", False),
    ("甲方：合成甲\n乙方：合成丙物流\n乙方应向甲方支付货款。", False), ("买方：合成丙物流\n卖方：合成甲", False)])
def test_who_pays_is_read_from_the_contract(head, pays):
    assert canvas_library._pays(head, "合成甲", "合成丙物流") is pays


def test_a_document_cannot_put_a_picture_or_link_on_the_page(ask, filed):  # noqa: F811
    filed([HEAD, "价款见 ![图](http://example.invalid/x) 与 <img src=x>。"])
    said = _asked(ask)[0].answer("")
    assert "](" not in said and "<img" not in said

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
    monkeypatch.setattr(lookup, "bind", lambda case: SimpleNamespace(root="root", head="edition"))
    monkeypatch.setattr(library, "snapshot", damaged)
    assert "现在读不了" in _asked(ask)[1]
    assert "现在读不了" in text and "| 付款方 | 收款方 |" in asked.answer("")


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


def test_numbers_are_read_whole():
    assert canvas_library.numbers("合同QH-HT-21约定，qh-ht-210、2026-03-01") == ["QH-HT-21", "QH-HT-210"]
