"""A physical record must support the whole assertion, including its qualifications."""
import pytest

from app.services.knowledge import engine, evidence, library, lookup, paths, review
from knowledge_fixtures import document
from test_knowledge_citation_binding import split_doc, verify
from test_knowledge_generated_claims import QUESTION, SOURCE
from test_knowledge_reference_scope import summary
from test_knowledge_service import bind, kb
from test_knowledge_wiki_edit import HEAD, change, desk, post, publish, row
from test_knowledge_wiki_publication import exports


@pytest.mark.parametrize("first,last", [("A", "B"), ("甲", "乙"), ("001", "002"), ("0001", "1"),
                                        ("HT101", "HT102"), ("甲字第11号", "乙字第12号")])
@pytest.mark.parametrize("separator", ["号", "", "号的", "的"])
def test_record_before_label_in_last_part(tmp_path, first, last, separator):
    source = f"合同 {first} 已签署，{last}{separator}合同金额900元。"
    doc = split_doc(tmp_path, first="合同 C 登记。", last=source)
    chunks = [(doc, doc["chunks"][-1])]
    for key, ok in ((first, False), (last, True)):
        question = f"合同 {key} 的金额？"
        for prefix in (f"合同 {key}", f"{key}{separator}合同"):
            verify(tmp_path, [doc], chunks, question, prefix + "金额900元。", answer_ok=ok, page_ok=ok)
    pos, start, end = evidence.source_positions(chunks, question)[doc["id"]]
    assert doc["locations"][pos]["text"][start:end] == last


@pytest.mark.parametrize("records", ["合同 A 和合同 B", "合同 A、合同 B", "A号合同以及B号合同", "合同 A 与 B"])
@pytest.mark.parametrize("amount", ["金额共900元", "的金额之和为900元", "合计金额900元"])
def test_listing_contracts_never_assigns_the_total_to_one(tmp_path, records, amount):
    doc = split_doc(tmp_path, first="合同 C 已签署。", last=records + amount + "。")
    for key in ("A", "B"):
        verify(tmp_path, [doc], [(doc, doc["chunks"][-1])], f"合同 {key} 金额？",
               f"合同 {key} 金额900元。", answer_ok=False, page_ok=False)


@pytest.mark.parametrize("source,correct,wrong", [
    ("低于", "小于", "不超过"), ("超过", "高于", "不少于"), ("不足", "不到", "高于"),
    ("不高于", "至多", "至少"), ("将近", "将近", "超过"), ("并不等于", "不等于", "等于"),
    ("≤", "不超过", "低于"), ("约", "大约", "至少"),
    ("不超", "不超过", "不足"), ("不得超出", "至多", "超过"),
])
def test_comparison_is_part_of_the_amount(tmp_path, source, correct, wrong):
    doc = document(tmp_path, 1, "金额.txt", f"合同甲金额{source}900.05美元。".encode())
    for prefix, ok in ((correct, True), (wrong, False), ("为", False)):
        verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "合同甲金额？",
               f"合同甲金额{prefix} USD 900.05。", answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("header,bound", [("最高金额", "不超过"), ("最低金额", "至少"), ("上限金额", "至多")])
def test_column_limit_is_not_an_exact_amount(tmp_path, header, bound):
    table = f"| 合同编号 | {header}（元） |\n|---|---|\n| A | 100 |"
    doc = document(tmp_path, 1, "明细.md", table.encode())
    for word, ok in (("为", False), (bound, True)):
        verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "合同 A 金额？",
               f"合同 A 金额{word}100元。", answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("claim,ok", [
    ("合同 A 为900。", False), ("合同 A 是100。", False), ("合同 A 是九百。", False),
    ("为900。", False), ("合同 A 为100.00元。", True), ("合同 A 等于人民币100元。", True),
    ("合同 A 为900（含税）。", False), ("合同 A 是一百整。", False), ("合同 A 900（税后）。", False),
])
def test_abbreviated_value_still_requires_a_unit(tmp_path, claim, ok):
    doc = document(tmp_path, 1, "金额.txt", "合同 A 金额100元。合同 B 金额900元。".encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "合同 A 金额？", claim, answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("source,correct,wrong", [
    ("甲已支付100元", "甲已付款100元", "乙已付款100元"),
    ("乙已到账100元", "乙已入账100元", "甲已入账100元"),
    ("甲已向乙支付100元", "甲已支付100元给乙", "乙已向甲付款100元"),
    ("甲已向乙支付100元", "甲已支付一百元给乙", "甲已支付100元给丙"),
    ("甲已支付100元给乙", "甲已向乙付款100元", "丙已向乙付款100元"),
    ("甲已向乙支付100元", "甲已支付给乙100元", "乙已支付给甲100元"),
    ("甲已向乙支付", "甲已付款给乙", "甲已付款给丙"),
    ("已支付100元，付款人甲，收款人乙", "甲已支付100元给乙", "乙已支付100元给甲"),
    ("甲已向乙支付1000元", "甲已支付1,000元给乙", "甲已支付1,000元给丙"),
    ("甲借给乙100元", "甲借给乙100元", "乙借给甲100元"),
    ("借款100元", "借款100元", "还款100元"),
    ("甲应支付900元，已支付第一期", "甲应付900元", "甲已支付900元"),
    ("已支付100元", "已付款100元", "尚未支付"),
    ("已付200元，未付520元", "未付为520元", "尚未付款"),
    ("甲已支付200元，未付五百元", "未付为500元", "未付为200元"),
    ("尚未付款", "未支付", "已付款"),
    ("退款申请100元，已到账20元", "已入账20元", "退款申请100元，已到账"),
    ("金额100元，已支付20元", "已支付20元", "金额100元，已支付"),
    ("甲已支付100元，乙支付金额100元", "甲已支付100元", "乙已支付100元"),
    ("甲已支付100元，乙已支付20元", "乙已支付20元", "乙已支付100元"),
    ("甲已支付", "甲已付款", "乙已支付"),
    ("退款不属于投资收益", "退款不是投资收益", "退款是投资收益"),
    ("退款不属于投资收益", "退款并非投资收益", "退款就是投资收益"),
    ("退款已经完成", "退款已完成", "退款失败"),
    ("张三已支付100元", "张三已付款100元", "李四已支付100元"),
    ("甲昨日已支付100元", "甲已于昨日支付100元", "乙昨日已支付100元"),
    ("张三 已向李四支付100元", "张三已支付100元给李四", "王五 已向李四付款100元"),
    ("甲昨日已付100元，甲今日已付200元", "甲今日已付200元", "甲今日已付100元"),
    ("甲支付失败", "甲付款失败", "甲已支付"),
    ("支付未完成", "付款未完成", "支付失败"),
    ("张三已支付100元", "张三为付款人", "李四为付款人"),
    ("张三未支付", "张三尚未付款", "李四未支付"),
    ("张三未能到账", "张三未能入账", "李四未能到账"),
    ("张三支付未完成", "张三付款未完成", "李四付款未完成"),
    ("张三付款失败", "张三支付失败", "张三为付款人"),
    ("已支付100元", "支付成功", "支付失败"),
    ("已到账100元", "已入账100元", "未能到账"),
    ("已支付100元", "已支付100元", "已支付100元，但未完成"),
])
def test_same_action_and_parties(tmp_path, source, correct, wrong):
    doc = document(tmp_path, 1, "明细.txt", f"合同 A {source}。".encode())
    for statement, ok in ((correct, True), (wrong, False)):
        verify(tmp_path, [doc], [(doc, doc["chunks"][0])], "合同 A 的情况？",
               f"合同 A {statement}。", answer_ok=ok, page_ok=ok)


@pytest.mark.parametrize("field,answer,ok,page_ok", [
    ("付款人是谁", "张三", True, True), ("付款人是谁", "李四", False, True),
    ("支付金额是多少", "900（含税）", False, False),
])
def test_short_answer_preserves_question_role(tmp_path, field, answer, ok, page_ok):
    doc = document(tmp_path, 1, "支付.txt", "合同 A 张三已支付100元。合同 B 李四已支付900元。".encode())
    verify(tmp_path, [doc], [(doc, doc["chunks"][0])], f"合同 A {field}？", answer,
           answer_ok=ok, page_ok=page_ok)


@pytest.mark.parametrize("extra", [
    "乙已收到这笔预付款。", "退款已经汇入乙的账户。", "预付款已全部退清。", "退款是投资收益。",
    "甲已将预付款退还给乙。", "乙已收到该笔退款。", "乙尚未收到预付款。",
    "退款已经完成。", "退款就是投资收益。", "退款应归类为投资收益。",
])
def test_return_condition_does_not_prove_an_independent_statement(tmp_path, extra):
    doc = split_doc(tmp_path, first="退货清单。", last=SOURCE)
    chunks = [(doc, doc["chunks"][-1])]
    verify(tmp_path, [doc], chunks, QUESTION, SOURCE, answer_ok=True, page_ok=True)
    verify(tmp_path, [doc], chunks, QUESTION, SOURCE + extra, answer_ok=False, page_ok=False)


@pytest.mark.parametrize("title,slug,ok", [
    ("合同KB-001退货办法", "合同kb-001退货办法", True),
    ("合同KB-001退货办法", "合同kb-002退货办法", False),
    ("合同KB-002退货办法", "合同kb-001退货办法", False),
    ("合同KB-001退货办法", "合同kb-001退款已到账", False),
])
def test_only_a_route_derived_from_the_verified_title_can_change_case(tmp_path, title, slug, ok):
    doc = document(tmp_path, 1, "原文.txt", SOURCE.encode())
    view = summary([doc], SOURCE)
    view["pages"][0].update(title=title, slug=slug)
    for workspace in (False, True):
        page, = review.project(view, tmp_path, workspace=workspace)["pages"]
        assert bool(page.get("masked")) != ok
        assert (page["content"] == SOURCE) == ok
        if ok:
            assert (page["title"], page["slug"]) == (title, slug)


@pytest.mark.parametrize("old", ["退款是投资收益。", "退款已经完成。", "退款就是投资收益。"])
def test_publication_and_history_recheck_old_claims(desk, old):
    client, window, _, view = desk
    root = paths.case_root("7")
    original = "合同 A 已签署，B号合同金额900元。合同 C 甲已支付100元。合同 D 借款100元。合同 E 甲已向乙支付100元。" + SOURCE
    doc = document(root / HEAD, 3, "明细.txt", original.encode())
    view["documents"].append(doc)
    native = view["pages"][-1]
    native.update(content=SOURCE, source_refs=[doc["id"]], chunk_refs=[doc["chunks"][0]["id"]])
    for name in ("view.json", "data/native.json"):
        engine.write(root / HEAD / name, view)

    wrong = ["合同 A 金额900元。", "合同 B 为900。", "合同 B 为900（含税）。", "合同 C 乙已支付100元。", "合同 D 还款100元。",
             "合同 E 甲已支付100元给丙。", "合同 E 乙已支付100元给甲。",
             "合同 C 支付失败。", SOURCE + "乙已收到这笔预付款。", SOURCE + old]
    # Simulate a previously published unsafe revision without bypassing the reader.
    before = library.state(root)
    head, folder = library.stage(root, HEAD)
    edit = dict(base=review.page_base(native, view), version=2, content=wrong[-1], targets={},
                updated_at="2026-12-18T00:00:00+00:00")
    event = dict(kind="wiki_edit", id="other", title=native["title"], version=2, restored=None)
    engine.write(folder / "view.json", dict(view, page_edits={"other": edit}, desk_edges=1, change=event))
    library.activate(root, before, head)
    snapshot = (folder / "view.json").read_bytes()
    bound = bind(client, window, request=3).json()
    assert row(bound, "other")["content"] == SOURCE
    pointer = library.state(root)
    for text in wrong:
        assert post(client, bound, "note", **change(bound, text, "other")).status_code == 400
        assert library.state(root) == pointer

    correct = "合同 B 金额900元。合同 C 甲已付款100元。合同 D 借款100元。合同 E 甲已支付100元给乙。"
    saved = publish(client, bound, **change(bound, correct, "other"))
    history = post(client, saved, "versions", id="other").json()["versions"]
    assert history[1]["pending"] and not history[1].get("restorable")
    pointer = library.state(root)
    assert post(client, saved, "note", wiki=True, id="other", version=3, restore=2).status_code == 400
    assert library.state(root) == pointer and (folder / "view.json").read_bytes() == snapshot
    restored = publish(client, saved, wiki=True, id="other", version=3, restore=1)
    assert row(restored, "other")["content"] == SOURCE
    restored = publish(client, restored, wiki=True, id="other", version=4, restore=3)
    fresh = bind(client, window, request=4).json()
    assert row(fresh, "other")["content"] == row(restored, "other")["content"] == correct
    assert lookup.wiki_page("7", "Topic")["content"] == SOURCE
    files, offline = exports(client, fresh)
    md = "\n".join(files.values())
    assert row(offline, "other")["content"] == correct and correct in md
    assert all(text not in md and text not in str(offline) and text not in str(history) for text in wrong)
