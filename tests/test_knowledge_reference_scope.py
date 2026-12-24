"""Check a claim against its own original, physical section and record."""
import json
import re

import pytest
from knowledge_fixtures import document, page, record_only
from test_knowledge_projection import HEAD, _reply, assets, workspace
from test_knowledge_service import bind, kb, opened

from app.services.knowledge import engine, evidence, library, lookup, offline, paths, review, vault


def summary(docs, text):
    chunks = [d["chunks"][-1] for d in docs]
    entry = page("p", "report", "核对结果", "summary", text,
                 [c["knowledge_id"] for c in chunks], [c["id"] for c in chunks])
    return {"documents": docs, "pages": [entry], "graph": {"nodes": [], "edges": []}}


def check(folder, docs, question, text, *, accepted, published=None):
    proof = [_reply(d, d["chunks"][-1]) for d in docs]
    answer, ids, held = evidence.verified_answer(folder, docs, proof, question, text)
    shown, = review.project(summary(docs, text), folder)["pages"]
    # A valid fact about another record is independently publishable on a
    # question-free page, but must not answer a question about this one.
    assert (not held, answer == text, not shown.get("excerpt")) == (
        accepted, accepted, accepted if published is None else published)
    if accepted:
        assert ids == [d["id"] for d in docs]
        assert not review.ungrounded_claim(text, "\n\n".join(d["chunks"][-1]["content"] for d in docs), question)
    return dict(text=answer, ids=ids, blocked=held)


@pytest.mark.parametrize("template", ["{}：", "《{}》", "## 《{}》\n", "{}\n", "**{}**：\n"])
@pytest.mark.parametrize("swap", [False, True])
def test_each_citation_has_its_own_scope(tmp_path, template, swap):
    docs = [document(tmp_path, 1, "甲合同.txt", "合同001金额100元。".encode()),
            document(tmp_path, 2, "乙合同.txt", "合同002金额900元。".encode())]
    # Deliberately reverse the order relative to retrieval.
    names = [template.format(d["name"]) for d in (docs if swap else reversed(docs))]
    text = f"{names[0]}合同002金额900元。\n{names[1]}合同001金额100元。"
    answer = check(tmp_path, docs, "合同001和合同002的金额？", text, accepted=not swap)
    _, links = evidence.reference_links(docs, answer)
    assert [r["ordinal"] for r in links] == ([] if swap else [0, 1])


@pytest.mark.usefixtures("record_only")
@pytest.mark.parametrize("left,right", [
    ("AA-100", "BB-200"), ("001", "002"), ("HT202601", "HT202602"),
    ("A-100", "B-200"), ("甲字第11号", "乙字第12号"), ("A", "B"),
])
@pytest.mark.parametrize("fact,other", [
    ("在甲地签署", "在乙地签署"), ("审批通过", "尚未批准"), ("已到账", "尚未到账"),
])
def test_non_monetary_claim_has_a_record_and_predicate(tmp_path, left, right, fact, other):
    claim = f"合同 {left} {fact}。"
    question = f"合同 {left} 的情况？"
    unrelated = f"合同 {right} {fact}。"
    single = document(tmp_path, 1, "记录.txt", unrelated.encode())
    check(tmp_path, [single], question, claim, accepted=False)
    both = document(tmp_path, 2, "记录.txt", (f"合同 {left} {other}。" + unrelated).encode())
    check(tmp_path, [both], question, claim, accepted=False)
    check(tmp_path, [both], question, unrelated, accepted=False, published=True)
    check(tmp_path, [both], f"合同 {right} 的情况？", unrelated, accepted=True)


@pytest.mark.usefixtures("record_only")
def test_non_monetary_claim_cannot_borrow_from_another_file_or_chunk(tmp_path):
    docs = [document(tmp_path, 1, "甲.txt", "合同001已批准。".encode()),
            document(tmp_path, 2, "乙.txt", "合同002已到账。".encode())]
    for name, allowed in (("甲", True), ("乙", False)):
        check(tmp_path, docs, "合同001审批情况？", f"《{name}.txt》\n合同001审批通过。", accepted=allowed)
        check(tmp_path, docs, f"{name}.txt：合同001审批情况？", "合同001审批通过。",
              accepted=allowed, published=True)
    # A forged index and matching reply are still not physical evidence.
    docs[0]["chunks"][0]["content"] = "合同001已到账。"
    check(tmp_path, docs[:1], "合同001是否到账？", "合同001已到账。", accepted=False)


@pytest.mark.parametrize("wording", ["已付", "已支付"])
def test_paid_and_unpaid_amounts_are_distinct(tmp_path, wording):
    doc = document(tmp_path, 1, "进度.txt", f"合同001{wording}12元，未付30元。".encode())
    for paid in ("已付", "已支付"):
        for amount in (12, 30):
            check(tmp_path, [doc], "合同001已支付多少？", f"合同001{paid}{amount}元。", accepted=amount == 12)
    check(tmp_path, [doc], "合同001未付多少？", "合同001未付30元。", accepted=True)


@pytest.mark.parametrize("earlier,allowed", [
    ("合同001金额900元。", False), ("合同001金额100美元。", False),
    ("合同001未记载金额。", False), ("合同001金额100.00元。", True),
    ("合同002金额900元。", True), ("合同001保证金900元。", True),
])
def test_other_sections_can_contradict_but_never_supply_the_claim(kb, earlier, allowed):
    window, _ = opened(kb)
    root = paths.case_root("7")
    folder = root / HEAD
    folder.mkdir()
    text = "合同001的金额为100元。"
    source = earlier + "\n" + "占位。\n" * 1700 + "合同001金额100元。"
    doc = document(folder, 1, "合同.txt", source.encode())
    assert len(doc["parts"]) >= 3
    view = summary([doc], text)
    engine.write(folder / "view.json", view)
    library.activate(root, library.state(root), HEAD)
    check(folder, [doc], "合同001金额？", text, accepted=allowed)
    article = lookup.wiki_page("7", "report", binding=lookup.bind("7"))
    visible, = bind(kb, window, request=2).json()["view"]["pages"]
    assert (article["content"] == text, visible["content"] == text, not visible.get("excerpt")) == (allowed,) * 3
    assert visible["source_refs"] == [doc["id"]]
    if not allowed:
        assert "合同001金额100元。" in article["content"] and earlier not in article["content"]


def test_conflict_is_never_exported_as_a_conclusion_or_edit(workspace, assets):
    root, _ = workspace
    folder = root / HEAD
    source = "合同001金额900元。\n" + "占位。\n" * 1700 + "合同001金额100元。"
    doc = document(folder, 3, "合同.txt", source.encode())
    claim = "合同001的金额为100元。"
    view = summary([doc], claim)
    projected = review.project(view, folder, workspace=True)
    view["resolutions"] = projected["_decision_keys"]
    kept = review.project(view, folder, workspace=True)
    markdown = vault.export(root, 1, kept)
    pages = "\n".join(p.read_text("utf8") for p in markdown.glob("*.md"))
    html = offline.export(root, library.state(root), kept, {}).read_text("utf8")
    data = json.loads(re.search(r'<script id="snapshot" type="application/json">(.*?)</script>', html)[1])
    row, = data["views"][0]["pages"]
    assert row["reviewed"] and row["excerpt"] and "draft" not in row
    assert "status: source-excerpt" in pages and claim not in pages and claim not in html
    assert "合同001金额100元。" in pages and "合同001金额100元。" in row["content"]

    native = summary([doc], "原稿")
    original, = native["pages"]
    edit = dict(base=review.page_base(original, native), version=2, updated_at="synthetic", targets={}, content=claim)
    revised = {**native, "page_edits": {"p": edit}}
    with pytest.raises(ValueError, match="原件"):
        review.project(revised, folder, workspace=True)
    edit["content"] = "修订说明"
    assert review.project(revised, folder, workspace=True)["pages"][0]["content"] == "修订说明"
    assert review.project(revised, folder)["pages"][0]["content"] == original["content"] == "原稿"
    assert original["version"] == 1
    original["title"] = claim
    assert review.project(native, folder)["pages"][0]["masked"]


@pytest.mark.parametrize("name", ["甲 合同.txt", "甲.txt"])
def test_suffix_citation_and_heading_do_not_depend_on_retrieval_order(tmp_path, name):
    docs = [document(tmp_path, 1, name, "合同001金额100元。".encode()),
            document(tmp_path, 2, "乙.txt", "合同002金额900元。".encode())]
    question = "合同001和合同002金额？"
    for first, last in [(name, "乙.txt"), ("乙.txt", name)]:
        for text in (f"合同001金额100元（{first}）。合同002金额900元（{last}）。",
                     f"{first}中，合同001金额100元。{last}中，合同002金额900元。"):
            check(tmp_path, docs, question, text, accepted=first == name)


def test_unsupported_chunk_and_missing_subject_stay_unconfirmed(tmp_path):
    source = "合同001金额100元。\n" + "占位。\n" * 1700 + "合同002金额900元。"
    doc = document(tmp_path, 1, "分片.txt", source.encode())
    check(tmp_path, [doc], "合同001金额？", "合同001金额100元。", accepted=False)
    doc = document(tmp_path, 2, "整页.txt", "合同001金额100元。合同002金额900元。".encode())
    last, = doc["chunks"]
    doc["chunks"].insert(0, {**last, "id": "first", "content": "合同001金额100元。"})
    last["content"] = "合同002金额900元。"
    check(tmp_path, [doc], "合同001金额？", "合同001金额100元。", accepted=False)


@pytest.mark.usefixtures("record_only")
@pytest.mark.parametrize("source,claim,allowed", [
    ("合同001在甲地签署。订单001在乙地签署。", "合同001在甲地签署。", True),
    ("合同001在甲地签署。订单001在乙地签署。", "合同001在乙地签署。", False),
    ("合同001在甲地签署。合同001在乙地签署。", "合同001在甲地签署。", False),
    ("合同001已批准。合同001审批未通过。", "合同001审批通过。", False),
    ("合同001在甲地签署。合同002在乙地签署。", "001在乙地签署。", False),
    ("合同001在甲地签署。合同002在乙地签署。", "001在甲地签署。", True),
    ("合同001在甲地签署。合同002在乙地签署。", "合同001签署地为甲地。", True),
    ("合同001审批通过。合同002尚未批准。", "合同002已批准。", False),
])
def test_number_without_type_and_counterevidence(tmp_path, source, claim, allowed):
    doc = document(tmp_path, 1, "核对.txt", source.encode())
    check(tmp_path, [doc], "合同001的情况？", claim, accepted=allowed)


def test_page_summary_and_slug_share_the_original_reference_scope(tmp_path):
    source = "合同001金额900元。\n" + "占位。\n" * 1700 + "合同001金额100元。"
    doc = document(tmp_path, 1, "原件.txt", source.encode())
    claim = "合同001金额100元"
    view = summary([doc], "可查原文")
    native, = view["pages"]
    native["summary"] = claim
    shown, = review.project(view, tmp_path, workspace=True)["pages"]
    assert shown["summary"] == "" and shown["content"] == "可查原文"
    native["slug"] = claim
    assert review.project(view, tmp_path)["pages"][0]["masked"]


def test_question_and_claim_cannot_select_different_contracts(tmp_path):
    doc = document(tmp_path, 1, "清单.txt", "合同001有效。合同002到期。".encode())
    check(tmp_path, [doc], "合同001状态？", "合同002到期。", accepted=False, published=True)
    check(tmp_path, [doc], "合同001状态？", "合同001有效。", accepted=False, published=True)  # Not an amount: the original is listed.
