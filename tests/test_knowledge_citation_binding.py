"""A user-visible citation must be supported by the original and the named retrieved part."""
import json
import re

import pytest
from knowledge_fixtures import document, record_only
from test_knowledge_projection import _reply
from test_knowledge_reference_scope import summary
from test_knowledge_service import bind, kb
from test_knowledge_wiki_edit import HEAD, change, desk, post, publish, row

from app import paths as app_paths
from app.services.knowledge import engine, evidence, library, lookup, paths, review


def verify(folder, docs, chunks, question, text, *, answer_ok, page_ok, displayed=None):
    """Query scope never supplies evidence to an independent Wiki projection."""
    proof = [_reply(d, c) for d, c in chunks]
    shown, refs, held = evidence.verified_answer(folder, docs, proof, question, text)
    view = summary(docs, text)
    view["pages"][0].update(source_refs=[c["knowledge_id"] for d, c in chunks],
                            chunk_refs=[c["id"] for d, c in chunks])
    page, = review.project(view, folder, workspace=True)["pages"]
    assert (not held, bool(page.get("editable"))) == (answer_ok, page_ok)
    if answer_ok:
        assert shown == (displayed or text)
        assert refs == list(dict.fromkeys(d["id"] for d, c in chunks))
        assert not review.ungrounded_claim(shown, "\n".join(c["content"] for d, c in chunks), question)
    else:
        assert shown != text
    if page_ok:
        assert not page.get("excerpt")
    else:
        assert page["pending"] and page["excerpt"] and page["draft"] == text
    return dict(text=shown, ids=refs, blocked=held)


@pytest.mark.parametrize("template", [
    "{fact}。来源：《{name}》", "{fact}。\n来源：《{name}》", "{fact}。见《{name}》。",
    "{fact}。\n**出处**：{name}", "{fact}，见《{name}》。", "{fact}（{name}）。",
    "《{name}》{fact}。", "## 《{name}》\n{fact}。", "来源：《{name}》\n{fact}。",
    "## 来源：《{name}》\n{fact}。", "{fact}。\n（来源：《{name}》）",
    "{fact}。\n- 来源：《{name}》", "{fact}。来源：《{name}》（第1页）。",
    "{fact}。\n出处为《{name}》", "- 来源：《{name}》\n{fact}。",
])
@pytest.mark.parametrize("reverse", [False, True])
def test_each_statement_has_its_own_source(tmp_path, template, reverse):
    facts = ["合同001金额100元", "合同002金额900元"]
    docs = [document(tmp_path, i, name, (fact + "。").encode())
            for i, (name, fact) in enumerate(zip(("甲 合同.txt", "乙合同.txt"), facts), 1)]
    chunks = [(d, d["chunks"][0]) for d in docs]
    if reverse:
        chunks.reverse()
    for swap in (False, True):
        text = "\n".join(template.format(fact=fact, name=doc["name"])
                         for fact, doc in zip(facts, reversed(docs) if swap else docs))
        answer = verify(tmp_path, docs, chunks, "合同001和合同002的金额？", text,
                        answer_ok=not swap, page_ok=not swap)
        _, links = evidence.reference_links(docs, answer)
        assert [link["ordinal"] for link in links] == ([] if swap else [0, 1])


@pytest.mark.usefixtures("record_only")
def test_trailing_source_never_becomes_the_next_heading(tmp_path):
    docs = [document(tmp_path, 1, "甲.txt", "合同001已批准。".encode()),
            document(tmp_path, 2, "乙.txt", "合同002已入账。".encode())]
    chunks = [(d, d["chunks"][0]) for d in docs]
    for first, last, ok in (("甲", "乙", True), ("乙", "甲", False)):
        text = f"合同001审批通过。来源：《{first}.txt》。合同002已到账。出处：《{last}.txt》。"
        verify(tmp_path, docs, chunks, "合同001和合同002的情况？", text, answer_ok=ok, page_ok=ok)
        text = f"合同001审批通过。来源：《{first}.txt》 合同002已到账。出处：《{last}.txt》。"
        verify(tmp_path, docs, chunks, "合同001和合同002的情况？", text, answer_ok=ok, page_ok=ok)
        text = f"核对如下。\n来源：《{first}.txt》\n合同001审批通过。\n来源：《{last}.txt》\n合同002已到账。"
        verify(tmp_path, docs, chunks, "合同001和合同002的情况？", text, answer_ok=ok, page_ok=ok)


def split_doc(folder, first="AA-100 金额100元。", last="BB-200 金额900元。", name="分片资料.txt"):
    source = first + "\n" + "合成占位。\n" * 800 + last
    doc = document(folder, 1, name, source.encode())
    assert len(doc["parts"]) == 2 and first in doc["chunks"][0]["content"] and last in doc["chunks"][1]["content"]
    return doc


@pytest.mark.parametrize("returned", [(1,), (0, 1), (1, 0)])
@pytest.mark.parametrize("where", ["question", "before", "after"])
def test_explicit_part_is_never_widened_to_the_whole_original(tmp_path, returned, where):
    doc = split_doc(tmp_path)
    chunks = [(doc, doc["chunks"][i]) for i in returned]
    for name, allowed in ((doc["parts"][0]["engine_name"], False),
                          (doc["parts"][1]["engine_name"], True), (doc["name"], True)):
        title = f"《{name}》"
        question = (title if where == "question" else "") + "BB-200 金额？"
        fact = "BB-200 金额900元。"
        text = {"question": fact, "before": title + fact, "after": fact + "来源：" + title}[where]
        answer = verify(tmp_path, [doc], chunks, question, text, answer_ok=allowed,
                        page_ok=where == "question" or allowed, displayed=text.replace(name, doc["name"]))
        if allowed:
            points = evidence.source_positions(chunks, question)
            block, start, end = points[doc["id"]]
            assert doc["locations"][block]["text"][start:end] == "BB-200"
            _, links = evidence.reference_links([doc], {**answer, "positions": points})
            if where != "question":
                assert len(links) == 1 and links[0]["position"] == [block, start, end]
        elif where == "question":
            assert evidence.source_positions(chunks, question) == {}


@pytest.mark.parametrize("name,template", [
    ("金额明细.txt", "{}"), ("甲 合同.txt", "**{}**"), ("合同001 记录.txt", "《{}》"),
    ("合同甲。原件.txt", "《{}》"),
])
def test_filenames_and_nonfirst_part_aliases_are_matched_in_full(tmp_path, name, template):
    doc = split_doc(tmp_path, name=name)
    chunks = [(doc, c) for c in reversed(doc["chunks"])]
    first, second = [p["engine_name"] for p in doc["parts"]]
    for title, allowed in ((first, False), (second, True), (second.replace("02 of", "03 of"), False)):
        text = "BB-200 金额900元。来源：" + template.format(title)
        verify(tmp_path, [doc], chunks, "BB-200 金额？", text, answer_ok=allowed, page_ok=allowed,
               displayed=text.replace(title, name))
    text = f"AA-100 金额100元。来源：《{name}》\nBB-200 金额900元。来源：《{name}》"
    verify(tmp_path, [doc], chunks, "AA-100 和 BB-200 金额？", text, answer_ok=True, page_ok=True)


def test_question_and_answer_part_scopes_must_intersect(tmp_path):
    doc = split_doc(tmp_path, first="BB-200 金额900元。")
    chunks = [(doc, c) for c in doc["chunks"]]
    first, second = [p["engine_name"] for p in doc["parts"]]
    for source, cite, allowed in ((first, second, False), (second, first, False),
                                  (first, doc["name"], True), (doc["name"], second, True)):
        text = f"《{cite}》BB-200 金额900元。"
        verify(tmp_path, [doc], chunks, f"《{source}》BB-200 金额？", text, answer_ok=allowed,
               page_ok=True, displayed=text.replace(cite, doc["name"]))


def test_part_names_with_the_same_original_cannot_be_exchanged(tmp_path):
    doc = split_doc(tmp_path)
    chunks = [(doc, c) for c in reversed(doc["chunks"])]
    for swap in (False, True):
        a, b = [p["engine_name"] for p in (reversed(doc["parts"]) if swap else doc["parts"])]
        text = f"AA-100 金额100元。来源：《{a}》\nBB-200 金额900元。来源：《{b}》"
        verify(tmp_path, [doc], chunks, "AA-100 和 BB-200 金额？", text, answer_ok=not swap,
               page_ok=not swap, displayed=text.replace(a, doc["name"]).replace(b, doc["name"]))


@pytest.mark.parametrize("first,allowed", [("BB-200 金额100元。", False), ("BB-200 金额900美元。", False),
                                           ("BB-200 未记载金额。", False), ("BB-200 金额900.00元。", True)])
def test_correct_part_still_obeys_counterevidence_elsewhere(tmp_path, first, allowed):
    doc = split_doc(tmp_path, first=first)
    name = doc["parts"][1]["engine_name"]
    text = f"《{name}》BB-200 金额900元。"
    verify(tmp_path, [doc], [(doc, doc["chunks"][1])], "BB-200 金额？", text, answer_ok=allowed,
           page_ok=allowed, displayed=text.replace(name, doc["name"]))


def test_two_attachments_with_the_same_name_are_not_unique_by_retrieval_order(tmp_path):
    docs = [document(tmp_path, 1, "合同.txt", "合同001金额100元。".encode()),
            document(tmp_path, 2, "合同.txt", "合同002金额900元。".encode())]
    text = "合同001金额100元。来源：《合同.txt》"
    verify(tmp_path, docs, [(d, d["chunks"][0]) for d in docs], "合同001金额？", text,
           answer_ok=False, page_ok=False)


def test_each_question_names_its_own_part(tmp_path):
    doc = split_doc(tmp_path)
    chunks = [(doc, c) for c in doc["chunks"]]
    first, last = [p["engine_name"] for p in doc["parts"]]
    text = "AA-100 金额100元。BB-200 金额900元。"
    for a, b, ok in ((first, last, True), (last, first, False)):
        question = f"《{a}》AA-100 金额？《{b}》BB-200 金额？"
        verify(tmp_path, [doc], chunks, question, text, answer_ok=ok, page_ok=True)


def test_forged_part_payload_is_not_evidence_even_with_a_real_hit_elsewhere(tmp_path):
    doc = split_doc(tmp_path)
    first, last = doc["chunks"]
    first["content"] = last["content"]
    text = f"《{doc['parts'][0]['engine_name']}》BB-200 金额900元。"
    verify(tmp_path, [doc], [(doc, last), (doc, first)], "BB-200 金额？", text,
           answer_ok=False, page_ok=False)


def test_wiki_keeps_an_explicit_part_on_the_published_page_and_edit(desk):
    client, window, _, _ = desk
    root = paths.case_root("7")
    folder = root / HEAD
    doc = split_doc(folder)
    first, last = [p["engine_name"] for p in doc["parts"]]
    good = f"BB-200 金额900元。来源：《{last}》"
    wrong = good.replace(last, first)
    view = summary([doc], good)
    view["pages"][0]["source_refs"] = [p["id"] for p in doc["parts"]]
    engine.write(folder / "view.json", view)
    current = bind(client, window, request=3).json()
    article = lookup.wiki_page("7", "report", binding=lookup.bind("7"))
    shown = row(current, "p")
    assert article["content"] == shown["content"] == good and shown["editable"]
    assert shown["source_refs"] == [doc["id"]] and shown["part"] == 2
    response = post(client, current, "note", **change(current, wrong, "p"))
    assert response.status_code == 400 and "原件" in response.json()["detail"]
    view["pages"][0]["content"] = wrong
    engine.write(folder / "view.json", view)
    held = row(bind(client, window, request=4).json(), "p")
    assert held["pending"] and held["excerpt"] and held["draft"] == wrong
    assert wrong not in lookup.wiki_page("7", "report")["content"]


def test_only_correct_trailing_attributions_can_be_published_and_exported(desk):
    client, window, _, view = desk
    root = paths.case_root("7")
    folder = root / HEAD
    left = document(folder, 3, "甲.txt", "合同001金额100元。".encode())
    right = document(folder, 4, "乙.txt", "合同002金额900元。".encode())
    view["documents"].extend((left, right))
    view["pages"][-1].update(source_refs=[right["id"], left["id"]],
                              chunk_refs=[d["chunks"][0]["id"] for d in (left, right)])
    for path in ("view.json", "data/native.json"):
        engine.write(folder / path, view)
    initial = bind(client, window, request=3).json()
    good = "合同001金额100元。来源：《甲.txt》\n合同002金额900元。来源：《乙.txt》"
    wrong = "合同001金额100元。来源：《乙.txt》\n合同002金额900元。来源：《甲.txt》"
    saved = publish(client, initial, **change(initial, good, "other"))
    pointer = library.state(root)
    response = post(client, saved, "note", **change(saved, wrong, "other"))
    assert response.status_code == 400 and "原件" in response.json()["detail"]
    assert library.state(root) == pointer
    reopened = bind(client, window, request=4).json()
    assert row(reopened, "other")["content"] == good
    assert lookup.wiki_page("7", "Topic")["content"] == "整理说明"
    assets = paths.web_assets()
    for name in ("marked.umd.js", "MARKED-LICENSE"):
        (assets / name).write_bytes((app_paths.ROOT / "static/knowledge" / name).read_bytes())
    for name in ("reader.js", "reader.css", "inter.woff2", "THIRD_PARTY_NOTICES.txt"):
        (assets / name).write_bytes(b"synthetic")
    markdown = root / post(client, reopened, "export").json()["folder"]
    md = "\n".join(path.read_text("utf8") for path in markdown.glob("*.md"))
    html = (root / post(client, reopened, "export", reader=True).json()["folder"]).read_text("utf8")
    snapshot = json.loads(re.search(r'<script id="snapshot" type="application/json">(.*?)</script>', html)[1])
    assert row({"view": snapshot["views"][0]}, "other")["content"] == good
    assert good in md and left["sha256"] in md and right["sha256"] in md
    assert all(line not in md and line not in html for line in wrong.splitlines())
