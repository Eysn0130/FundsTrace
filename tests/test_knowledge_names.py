"""Names in the Wiki that the originals do not show to be complete, titles for held entries and broken links. Synthetic."""
import json

import pytest
from knowledge_fixtures import document, page

from app.services.knowledge import review
from app.services.knowledge.person_names import Names, person
from app.services.knowledge.wiki_links import without_broken

RECEIPT = "今收到林合成交来借款人民币 120,000.00 元。"
WITNESS = "吴见证：确认林合成与周测试之间的款项。"


def project(folder, sources, pages):
    documents = [document(folder, n, f"资料{n}.txt", text.encode()) for n, text in enumerate(sources, 1)]
    made = []
    for n, (title, kind, content, refs) in enumerate(pages, 1):
        made.append(page(f"p-{n}", f"entity/{title}" if kind == "entity" else f"summary/{n}", title, kind, content,
                         [f"doc-{ref}-1|x" for ref in refs], [f"chunk-{ref}-1" for ref in refs]))
    view = {"pages": made, "documents": documents, "graph": {"nodes": [{"slug": p["slug"], "title": p["title"]} for p in made], "edges": []}}
    return review.project(view, folder)


def test_a_cut_name_is_held_on_every_page_that_uses_it(tmp_path):
    shown = project(tmp_path, [RECEIPT, WITNESS, "出借人：林合成，联系电话未提供。"], [
        ("林合", "entity", "林合交来借款。", [1]), ("吴见证", "entity", "吴见证确认[[entity/林合|林合]]与周测试之间的款项。", [2]),
        ("林合成", "entity", "林合成是出借人。", [3]), ("周测试", "entity", "与周测试之间的款项。", [2])])
    first, witness, whole, other = shown["pages"]
    assert first["pending"] and first["risk"] == "name" and first["riskText"] == "林合"
    assert first["title"] == "待核：今收到林合成交来借款人民币 120,000.00 元" and RECEIPT in first["content"]
    assert witness["pending"] and witness["risk"] == "name" and not whole.get("pending") and not other.get("pending")
    kept = json.dumps([{k: v for k, v in p.items() if k not in ("draft", "riskText")} for p in shown["pages"]] + [shown["graph"]], ensure_ascii=False)
    assert "林合" not in kept.replace("林合成", "")


# The last character of each name can begin a verb, or link two words, as well.
@pytest.mark.parametrize("full", ["林合成", "丁测试", "周立付", "陈国交", "吴向", "何为", "欧阳成", "欧阳立付"])
@pytest.mark.parametrize("settled", [False, True])
def test_the_end_of_a_name_must_be_seen_somewhere_in_the_case(full, settled):
    texts = {"a": [f"今收到{full}交来借款 100.00 元。"], "b": [f"出借人：{full}\n身份证号未提供。"] if settled else []}
    names = Names(texts)
    assert names.whole(full) is settled
    for size in range(1, len(full)):
        assert not names.whole(full[:size])
        assert names.risk(f"{full[:size]}出借。", ("a",), {full[:size]}) == full[:size]
    assert names.risk(f"{full}交来借款。", ("a",), {full, full[:-1]}) == (None if settled else full)


def test_two_people_whose_names_begin_alike_stay_apart():
    names = Names({"a": ["出借人：林合。"], "b": ["借款人：林合成。"], "c": ["今收到林合成交来借款。"]})
    assert names.whole("林合") and names.whole("林合成")
    assert names.risk("林合出借。", ("a",), {"林合", "林合成"}) is None and names.risk("林合成借款。", ("b",), {"林合", "林合成"}) is None
    # Who brought this money cannot be told from this original.
    assert names.risk("林合交来借款。", ("c",), {"林合", "林合成"}) == "林合"
    assert names.risk("林合成交来借款。", ("c",), {"林合", "林合成"}) == "林合成"


def test_a_line_broken_by_the_page_width_is_no_end_of_a_name():
    wide = "双方经过充分协商一致同意于二零二五年三月五日由出借人向借款人林合\n成交付借款人民币壹拾贰万元整，双方确认以上内容真实无误并签字为证明。"
    assert not Names({"a": [wide]}).whole("林合") and Names({"a": ["出借人林合\n借款人周测试"]}).whole("林合")


def test_words_a_name_cannot_end_in_and_different_links_settle_it():
    assert Names({"a": ["林合的账户"]}).whole("林合") and Names({"a": ["确认林合成与周测试"]}).whole("林合成")
    assert not Names({"a": ["确认林合与周测试"]}).whole("林合") and Names({"a": ["确认林合与周测试，林合向他付款"]}).whole("林合")
    assert not Names({"a": ["林合成为借款人"]}).whole("林合成") and Names({"a": ["丁 测试 | B2　无"]}).whole("丁测试")


@pytest.mark.parametrize("title", ["借款合同", "付款凭证", "金额", "合成丙物流有限公司", "工商银行", "项目部", "QH-RX-739", "王经理", "银行回单"])
def test_other_entries_are_not_checked_as_people(title):
    assert person(title) is None


def test_a_held_entry_is_titled_with_words_of_its_original(tmp_path):
    source = "登记说明\n本次退款申请登记的金额为人民币 8600.00 元，登记日期为 2026 年 11 月 8 日。\n尚未收到银行入账回单，不能确认退款是否到账。"
    shown = project(tmp_path, [source], [("退款已到账", "summary", "退款已到账。", [1]), ("退款全部到账", "summary", "退款已到账。", [1])])
    titles = [p["title"] for p in shown["pages"]]
    assert titles == ["待核：尚未收到银行入账回单，不能确认退款是否到账", "待核：尚未收到银行入账回单，不能确认退款是否到账（2）"]
    assert all(p["pending"] and p["slug"].startswith("review/") for p in shown["pages"])


def test_a_title_never_shows_part_of_a_number():
    title = review.source_title(["甲乙双方确认本次交付的全部设备款项合计为人民币 1,234,567.00 元整"], "设备款", set())
    assert title == "待核：甲乙双方确认本次交付的全部设备款项合计为人民币…"


@pytest.mark.parametrize("broken, whole", [
    ("见[[entity/借款合同|借款合同]。", "见借款合同。"), ("见[entity/借款合同|借款合同]]。", "见借款合同。"), ("见[[entity/借款合同|借款合同", "见借款合同"),
    ("见[[entity/借款合同]。", "见借款合同。"), ("见[[entity/a|甲]]、[[entity/b|乙]。", "见[[entity/a|甲]]、乙。"),
    ("`[[a|b]` 与 [[a|b]", "`[[a|b]` 与 b"), ("```\n[[a|b]\n```\n[[a|b]", "```\n[[a|b]\n```\nb"), ("\\[[a|b]", "\\[[a|b]"), ("[1][2] [甲](x)", "[1][2] [甲](x)")])
def test_broken_links_become_their_words(broken, whole):
    assert without_broken(broken) == whole


def test_a_page_never_shows_a_broken_link(tmp_path):
    shown = project(tmp_path, ["借款合同约定按月付息。"], [("合同说明", "summary", "[[entity/借款合同|借款合同]约定按月付息。", [1])])
    assert shown["pages"][0]["content"] == "借款合同约定按月付息。"
