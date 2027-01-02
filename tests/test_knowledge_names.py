"""Names in the Wiki that the originals do not show to be complete, titles for held entries and broken links. Synthetic."""
import json
import weakref

import pytest
from knowledge_fixtures import document, page

from app.services.knowledge import review
from app.services.knowledge.person_names import Names, flowing, people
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


def test_a_link_in_words_of_the_original_leaves_the_sentence_as_it_is(tmp_path):
    shown = project(tmp_path, [RECEIPT, "出借人：林合成，联系电话未提供。"], [
        ("林合", "entity", "林合交来借款。", [1]), ("林合成", "entity", "林合成是出借人。", [2]),
        ("收据", "concept", "今收到[[entity/林合|林合]]成交来借款人民币 120,000.00 元。", [1, 2])])
    first, _, receipt = shown["pages"]
    assert first["pending"] and first["title"].startswith("待核：")
    # Read without its links, it is the original's sentence, and the title of the held page does not stand in the middle of it.
    assert f"今收到[[{first['slug']}|林合]]成交来借款人民币 120,000.00 元。" in receipt["content"]
    assert not receipt.get("pending") and receipt["content"].count("120,000.00") == 1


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


@pytest.mark.parametrize("texts", [
    ["今 收 到 林 合 成 交 来 借 款"], ["今收到借款人林合\n成交来借款 100.00 元。"], ["今收到借款人林合\r\n成交来借款 100.00 元。"],
    ["双方经过充分协商一致同意于本日由出借人向借款人林合  \n成交付借款人民币壹拾贰万元整，双方确认。\n开户行 ICBC 账号 6222000000000000 2026-03-05 10:11:12"],
    ["双方经过充分协商一致同意于本日由出借人向借款人林合", "成交付借款人民币壹拾贰万元整，双方确认以上内容无误。"], ["今收到林合𠮷交来借款"],
    ["兹有借款人：林合\n成因资金周转向出借人\n借款人民币五万元整。"], ["兹有借款人：林合\n成向出借人借款\n人民币五万元整。"], ["付款人：林合\n成\n事由：借款"], ["付款人：林合\n成联系电话：无"],
    ["中国工商银行个人客户账户交易明细清单\n日期 金额 户名\n2025-03-05 5000.00 林合\n成\n2025-03-06 5000.00 周测\n试"],
    ["中国工商银行个人客户账户交易明细清单\n交易时间 金额 户名\n2025-03-05 5,000.00 林合\n10:11:12 成\n2025-03-06 5,000.00 周测\n10:11:12 试"],
    ["日期 户名\n2025-03-05 林合\n10:11:12 成"], ["电话 户名\n13800000000 林合\n5678 成"], ["付款人：林合\n银行转账五万元"],
    ["日期 摘要 金额 户名\n2025-03-05 网银转账 5,000.00 林合\n备注：借款 成\n2025-03-06 货款 6,000.00 周测试"],
    ["日期 摘要 金额 户名\n2025-03-05 网银转账 5,000.00 林合\n备注：借款 元\n2025-03-06 货款 6,000.00 周测试"], ["借款人：林合□来款"], ["借款人：林合·买提"], ["今收到林合 成交来借款"], ["林合现已归还，林合说将付款"]],
    ids=["spaced", "narrow", "crlf", "mixed widths", "page end", "rare character", "narrow label", "narrow label 2", "one character", "narrow label 3", "wrapped cell", "two wrapped cells", "wrapped time", "wrapped phone", "prose behind", "wrapped remark", "wrapped 元", "unread sign", "dot", "gap", "verb"])
def test_layout_proves_no_name(texts):
    assert not Names({"a": texts}).whole("林合")


def test_words_a_name_cannot_end_in_and_different_links_settle_it():
    assert Names({"a": ["林合的账户"]}).whole("林合") and Names({"a": ["确认林合成与周测试"]}).whole("林合成")
    assert not Names({"a": ["确认林合与周测试"]}).whole("林合") and Names({"a": ["确认林合与周测试，林合向他付款"]}).whole("林合")
    assert not Names({"a": ["林合成为借款人"]}).whole("林合成") and Names({"a": ["丁 测试 | B2　无"]}).whole("丁测试")


@pytest.mark.parametrize("title", ["借款合同", "付款凭证", "金额", "合成丙物流有限公司", "工商银行", "项目部", "江北区", "石材", "白酒", "QH-RX-739", "王经理", "银行回单"])
def test_other_entries_are_not_checked_as_people(title):
    assert not people(title)


def test_a_held_entry_is_titled_with_words_of_its_original(tmp_path):
    source = "登记说明\n本次退款申请登记的金额为人民币 8600.00 元，登记日期为 2026 年 11 月 8 日。\n尚未收到银行入账回单，不能确认退款是否到账。"
    shown = project(tmp_path, [source], [("退款已到账", "summary", "退款已到账。", [1]), ("退款全部到账", "summary", "退款已到账。", [1])])
    titles = [p["title"] for p in shown["pages"]]
    assert titles == ["待核：尚未收到银行入账回单，不能确认退款是否到账", "待核：本次退款申请登记的金额为人民币 8600.00 元，登记…"]
    assert all(p["pending"] and p["slug"].startswith("review/") for p in shown["pages"])


def test_a_title_never_shows_part_of_a_number():
    title = review.source_title([("资料", "甲乙双方确认本次交付的全部设备款项合计为人民币 1,234,567.00 元整")], "设备款", set())
    assert title == "待核：甲乙双方确认本次交付的全部设备款项合计为人民币…"


@pytest.mark.parametrize("broken, whole", [
    ("见[[entity/借款合同|借款合同]。", "见借款合同。"), ("见[entity/借款合同|借款合同]]。", "见借款合同。"), ("见[[entity/借款合同|借款合同", "见借款合同"),
    ("见[[entity/借款合同]。", "见借款合同。"), ("见[[entity/a|甲]]、[[entity/b|乙]。", "见[[entity/a|甲]]、乙。"),
    ("`[[a|b]` 与 [[a|b]", "`[[a|b]` 与 b"), ("```\n[[a|b]\n```\n[[a|b]", "```\n[[a|b]\n```\nb"), ("\\[[a|b]", "\\[[a|b]"), ("[1][2] [甲](x)", "[1][2] [甲](x)"),
    ("[[entity/a|`甲`]]", "[[entity/a|`甲`]]"), ("[entity/a|甲]", "甲"), ("[[entity/a|借款[合同]]", "借款[合同]"), ("[[entity/a|甲\n]]", "甲\n"),
    ("[[a|b 与 [[c|d]]", "b 与 [[c|d]]"), ("[[[entity/a|甲]]]", "[[[entity/a|甲]]]"), ("[[]]", ""), ("[[1,2],[3,4]]", "[[1,2],[3,4]]"),
    ("| [[entity/a\\|甲] | x |", "| 甲 | x |")])
def test_broken_links_become_their_words(broken, whole):
    assert without_broken(broken) == whole


def test_a_page_never_shows_a_broken_link(tmp_path):
    shown = project(tmp_path, ["借款合同约定按月付息。"], [("合同说明", "summary", "[[entity/借款合同|借款合同]约定按月付息。", [1])])
    assert shown["pages"][0]["content"] == "借款合同约定按月付息。"


@pytest.mark.parametrize("cut, full", [("胡建", "胡建国"), ("吕国", "吕国成"), ("曾文", "曾文广"), ("康立", "康立新"), ("淳于", "淳于成")])
def test_every_surname_is_checked(cut, full):
    names = Names({"a": [f"今收到{full}交来借款 100.00 元。"]})
    assert people(cut) == [cut] and names.risk(f"{cut}交来借款。", ("a",), {cut}) == cut


def test_a_cut_name_without_an_entry_of_its_own_is_found_through_the_complete_one():
    names = Names({"a": [RECEIPT], "b": ["林合成的账户已核对。"]})
    assert names.risk("林合交来借款。", ("a",), {"林合成"}) == "林合" and names.risk("林合成交来借款。", ("a",), {"林合成"}) is None
    # Words that the original itself has are no cut name.
    assert Names({"a": ["付款人：高兴建", "高兴地确认"]}).risk("高兴地确认。", ("a",)) is None


def test_an_overlong_name_and_titles_with_names_are_held(tmp_path):
    assert Names({"a": [RECEIPT]}).risk("林合成交交款。", ("a",), {"林合成交"}) == "林合成交"
    assert people("出借人林合") == people("出借人：林合") == ["林合"] and people("林合/周测试") == people("林合与周测试") == ["林合", "周测试"]
    shown = project(tmp_path, [RECEIPT], [("林合", "entity", "林合交来借款。", [1]), ("林合借款收据", "summary", "收到借款。", [1])])
    assert all(p["pending"] and p["risk"] == "name" and "林合成" in p["title"] for p in shown["pages"])


def test_a_word_that_is_also_a_surname_casts_no_doubt():
    names = Names({"a": ["甲方：方明远，乙方：周测试。"], "b": ["今收到方明远交来借款。"], "c": ["于2025年"], "d": ["借款人：于文静。"], "e": ["于文静交来"]})
    assert names.risk("方明远交来借款。", ("b",), {"方明远"}) is None and names.risk("于文静交来。", ("e",), {"于文静"}) is None


def test_names_are_forgotten_with_the_view():
    names = Names({"a": [RECEIPT]})
    names.risk("林合", ("a",), {"林合"})
    gone = weakref.ref(names)
    del names
    assert gone() is None


@pytest.mark.parametrize("text", [
    "甲乙双方确认本次交付的全部设备款项合计人民币壹拾贰万元整，另付运费", "甲乙双方确认本次交付的全部设备款项合计人民币 1 234 567.00 元整",
    "双方确认本次交付所使用的收款卡号为 6222 0212 3456 7890 123", "甲乙双方确认本次交付的全部设备款项合计为 -500.00 元整，另付"])
def test_a_shortened_title_shows_no_part_of_a_figure(text):
    title = review.source_title([("资料", text)], "设备款", set())
    assert title.endswith("…") and not any(char in title for char in "0123456789壹贰万")


def test_a_title_keeps_names_and_denials_whole():
    text = "双方经过充分协商一致同意于二零二五年三月由出借人甲向林合成交付借款人民币"
    assert review.source_title([("资料", text)], "借款", set(), {"林合成"}).endswith("向…")
    text = "双方确认全部设备款项已经结清并且已经实际到账的说法经双方核对不属实"
    assert review.source_title([("资料.txt · 原文 · 第 1 行", text)], "设备款", set()) == "待核：资料.txt · 原文 · 第 1 行"


def test_two_held_entries_quote_different_sentences():
    taken = set()
    passages = [("资料", "退款申请已登记。退款尚未到账。")]
    assert [review.source_title(passages, "退款", taken) for _ in range(3)] == ["待核：退款申请已登记", "待核：退款尚未到账", "待核：退款申请已登记（2）"]


def test_an_edit_may_link_to_a_held_entry(tmp_path):
    documents = [document(tmp_path, 1, "收据.txt", RECEIPT.encode()), document(tmp_path, 2, "合同.txt", "借款合同约定按月付息。".encode())]
    pages = [page("p-1", "entity/林合", "林合", "entity", "林合交来借款。", ["doc-1-1|x"], ["chunk-1-1"]),
             page("p-2", "entity/借款合同", "借款合同", "entity", "借款合同约定按月付息。", ["doc-2-1|x"], ["chunk-2-1"])]
    view = {"pages": pages, "documents": documents, "graph": {"nodes": [{"slug": p["slug"], "title": p["title"]} for p in pages], "edges": []}}
    title = review.project(view, tmp_path)["pages"][0]["title"]
    for alias in (title, "待核条目 3fa9c1b2d4"):
        edit = review.StoredRevision(base=review.page_base(pages[1], view), version=2, updated_at="2026-01-01", targets={"entity/林合": "p-1"},
                                     content=f"借款合同约定按月付息。参见[[entity/林合|{alias}]]")
        shown = review.project({**view, "page_edits": {"p-2": edit}}, tmp_path, workspace=True)["pages"][1]
        assert shown["edited"] and f"[[{shown['out_links'][0]}|{title}]]" in shown["content"] and not shown.get("revision_held")


def test_columns_and_aligned_signatures_show_complete_names():
    statement = "2025-03-05 转账 林合成 工商银行江北支行 5,000.00\n2025-03-06 转账 周测试 建设银行江北支行 6,000.00"
    contract = "借款人（乙方）：周测试 身份证号：未提供\n担保人（丙方） 方明远 联系电话 未提供\n借款人（签字）：林　合"
    names = Names({"a": [statement], "b": [contract]})
    assert all(names.whole(name) for name in ("林合成", "周测试", "方明远", "林合"))


@pytest.mark.parametrize("text", [
    "2025-03-05 贷 林合成 工商银行江北支行 5,000.00", "2025-03-05 5,000.00 工商银行江北支行 林合成\n2025-03-06 6,000.00 建设银行江北支行 周测试",
    "收条\n今收到周测试交来借款。\n收款人（签字）：林合成\n2025年3月5日", "2025-03-05 10:11:12 林合成\n好的，收到了，明天我去银行把钱转给你，请注意查收",
    "1 男 林合成 员工", "借款人姓名：林合成\n借款金额：50000元\n借款日期：2025-03-05", "付款人户名：林合成\n付款方式：微信转账\n交易金额：5000.00元",
    "收款人：林合成\n付款金额：5000元", "20250305 5,000.00 林合成\n20250306 6,000.00 周测试",
    "中国工商银行个人客户账户交易明细清单\n日期 金额 户名\n2025-03-05 5000.00 林合成\n合计 5000.00"], ids=["after a sign", "last column", "signature and date", "chat", "roster", "form", "slip", "amount", "compact date", "last row"])
def test_ordinary_rows_show_where_a_name_ends(text):
    assert Names({"a": [text]}).whole("林合成")


def test_an_unproven_full_name_betrays_its_beginning():
    names = Names({"a": [RECEIPT]})
    assert names.risk("林合交来借款。", ("a",), {"林合成"}) == "林合" and names.risk("林合现已归还。", ("a",), {"林合现"}) == "林合现"
    assert Names({"a": ["林合尚未归还。"]}).risk("林合尚", ("a",), {"林合尚"}) == "林合尚"


def test_a_common_word_is_no_shorter_person():
    names = Names({"a": ["借款人：高兴国。"], "b": ["今收到高兴国交来借款。"], "c": ["很高兴。"]})
    assert names.risk("高兴国交来借款。", ("b",), {"高兴国"}) is None


@pytest.mark.parametrize("text, title", [
    ("林合成 5,000.00\n2025-03-06 周测试 6,000.00", "林合成 5,000.00"), ("设备款 5,000.00\n2 台设备运费另计", "设备款 5,000.00"),
    ("设备款人民币 120,\n000.00 元", "设备款人民币 120,000.00 元")])
def test_figures_on_two_lines_are_joined_only_when_unfinished(text, title):
    assert review.source_title([("资料", flowing([text], headings=True))], title[:3], set()) == "待核：" + title
