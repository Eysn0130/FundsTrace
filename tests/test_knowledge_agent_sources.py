"""Only an original cited at the correct part can support a fact delivered to the user."""
import json
from types import SimpleNamespace

import pytest

from app.services.knowledge import agent, engine, excerpts, review
from knowledge_fixtures import document
from test_knowledge_projection import _reply
from test_knowledge_reference_scope import summary


@pytest.fixture
def ask(tmp_path, monkeypatch):
    profile = tmp_path / "profile"
    profile.mkdir()
    (profile / "package.json").write_text("{}")
    (profile / "cordis.patch.yml").write_text("synthetic")
    store = SimpleNamespace(root=tmp_path, p=9)
    monkeypatch.setattr(agent, "endpoint", lambda _: dict(mcp="synthetic", bearer="synthetic"))
    monkeypatch.setattr(agent, "profile_text", lambda *args: "synthetic")

    def run(retrieved, question, answer):
        pages = []
        retrieved = retrieved if isinstance(retrieved, list) else [retrieved]

        def respond(*args, **kwargs):
            provider.calls.append(dict(role="dsh", tools=["read_wiki"], tool_replies=1))
            return SimpleNamespace(returncode=0, stdout=answer.encode())

        def begin(rows):
            pages.extend(rows)
            return 0

        provider = SimpleNamespace(model="synthetic", dsh_key="synthetic", port=9, calls=[], start_question=begin,
                                   excerpts=None,
                                   tool_evidence=[_reply(doc, doc["chunks"][-1]) for doc in retrieved])
        run.provider = provider
        monkeypatch.setattr(agent, "subprocess", SimpleNamespace(run=respond))
        response, stats = agent.ask(store, provider, question, harness={"node": "synthetic", "profile": profile},
                                    cli="synthetic", scratch=tmp_path / "scratch")
        return response, stats, pages

    return run


@pytest.mark.parametrize("where", ["question", "answer"])
@pytest.mark.parametrize("name", ["合同001 记录.txt", "合同甲。原件.txt"])
def test_part_labels_with_spaces_and_punctuation_survive_the_second_check(tmp_path, ask, where, name):
    raw = ("AA-100 金额100元。\n" + "合成占位。\n" * 800 + "BB-200 金额900元。").encode()
    doc = document(tmp_path, 1, name, raw)
    engine.write(tmp_path / "view.json", summary([doc], "整理说明"))
    for part in (0, 1):
        label = doc["parts"][part]["engine_name"]
        for prefix in (label, f"《{label}》"):
            question = (prefix + " " if where == "question" else "") + "BB-200 金额？"
            answer = (prefix + " " if where == "answer" else "") + "BB-200 金额900元。"
            response, stats, _ = ask(doc, question, answer)
            assert stats["source_guard"] == (part == 0)
            assert ("900元" in response) == (part == 1)
            _, held, _ = ask(doc, question, answer.replace("900元", "100元"))
            assert held["source_guard"]


def test_unpublished_page_cannot_be_offered_to_the_agent_even_as_a_title(tmp_path, ask):
    doc = document(tmp_path, 1, "合成资料.txt", "BB-200 金额900元。".encode())
    view = summary([doc], "整理说明")
    [page] = view["pages"]
    draft = {**page, "id": "syn-hidden", "slug": "syn-hidden", "title": "合成未发布页", "status": "draft"}
    view["pages"].append(draft)
    engine.write(tmp_path / "view.json", view)
    _, stats, visible = ask(doc, "BB-200 金额？", "BB-200 金额900元。")
    assert not stats["source_guard"]
    assert [p["slug"] for p in visible] == [page["slug"]]
    messages = [{"role": "assistant", "tool_calls": [
        {"id": "one", "function": {"name": "mcp__fundstrace__wiki_search"}}]},
        {"role": "tool", "tool_call_id": "one", "content": [draft, page]}]
    review.model_evidence(messages, [draft, page])
    assert [item["slug"] for item in json.loads(messages[1]["content"])["pages"]] == [page["slug"]]


HT93, HT94 = "合同 QH-HT-93 价款为 90.00 元。", "合同 QH-HT-94 价款为 80.00 元。"
ASK93 = "合同 QH-HT-93 的价款是多少？"


@pytest.mark.parametrize(("files", "hit", "question", "said", "rows", "scans"), [
    # The search missed the file: the original is listed, and a retrieved scan that misread the number is named.
    ([(HT93, 0), ("无关。", 0)], [1], ASK93, "漏掉了写有 QH-HT-93 的", [1], []),
    ([(HT93, 0), ("合同 QH-HT-98 价款为 9.00 元。", 1)], [1], ASK93, "漏掉了写有 QH-HT-93 的", [1], [2]),
    ([(HT93, 0), ("合同 QH-HT-98 价款为 9.00 元。", 1)], [0, 1], ASK93, "图像识别稿", [1], [2]),
    ([(HT93, 1), ("无关。", 0)], [1], ASK93, "漏掉了写有 QH-HT-93 的", [], [1]),
    # Only the number that was really missed is named.
    ([(HT93, 0), (HT94, 0)], [0], "合同 QH-HT-93 和合同 QH-HT-94 各多少钱？", "漏掉了写有 QH-HT-94 的", [1, 2], []),
    # A number the originals lack, and one they spell in two ways, keep the plain notice.
    ([(HT93, 0), ("无关。", 0)], [1], "合同 QH-ZZ-99 的价款是多少？", "未找到完整编号 QH-ZZ-99", None, None),
    ([(HT93, 0), (HT94.replace("QH-HT-94", "Qh-HT-93"), 0), ("无关。", 0)], [2], ASK93, "未找到完整编号", None, None),
    ([(HT93, 0), (HT94.replace("QH-HT-94", "Qh-HT-93"), 0), ("无关。", 1)], [0, 1, 2], ASK93, "图像识别稿", None, None),
    # Without a number in the question, the retrieved originals answer with the sentences that use its words.
    ([("价款 90 元。", 0), ("价款 9 元。", 1)], [0, 1], "价款是多少？", "图像识别稿", [1], [2]),
])
def test_originals_the_search_missed_or_mixed_with_scans(tmp_path, ask, files, hit, question, said, rows, scans):
    docs = [document(tmp_path, i, f"合成{i}.md", text.encode()) for i, (text, _) in enumerate(files, 1)]
    for doc, (_, scan) in zip(docs, files):
        if scan:
            doc["scans"] = {"1": "合成"}
    engine.write(tmp_path / "view.json", {**summary(docs, "整理说明"), "documents": docs})
    response, stats, _ = ask([docs[i] for i in hit], question, "没有找到。")
    listed = ask.provider.excerpts
    assert stats["source_guard"] and said in response and "missing" not in stats
    if rows is None:
        assert listed is None
        return
    ids = [doc["id"] for doc in docs]
    assert [row["id"] for row in listed["rows"]] == [ids[i - 1] for i in rows]
    assert [found for text, found in listed["notes"] if text == excerpts.SCANNED] == ([[ids[i - 1] for i in scans]] if scans else [])
    assert set(ask.provider.verified_ids) >= {ids[i - 1] for i in rows + scans}


def test_an_answer_that_mixes_two_records_lists_what_each_original_says_about_the_asked_one(tmp_path, ask):
    old, notice, new = (
        "协议编号：QH-ZF-31\n本协议总价为人民币 66000.00 元。",
        "协议 QH-ZF-31 已于 2026 年 6 月 1 日作废，由协议 QH-ZF-32 取代。",
        "协议编号：QH-ZF-32\n本协议总价为人民币 71000.00 元。")
    docs = [document(tmp_path, i, f"合成{i}.txt", text.encode()) for i, text in enumerate((old, notice, new), 1)]
    engine.write(tmp_path / "view.json", {**summary(docs, "整理说明"), "documents": docs})
    _, stats, _ = ask(docs, "协议 QH-ZF-31 的总价是多少，还有效吗？",
                      "协议 QH-ZF-32 已于 2026 年 6 月 1 日作废，由协议 QH-ZF-31 取代。")
    assert stats["guard_reason"] == "identifier_conflict"
    text = "\n".join(row["text"] for row in ask.provider.excerpts["rows"])
    # Both sides are shown, and the other agreement's amount is not.
    assert "66000.00" in text and notice in text and "71000.00" not in text


def test_a_question_without_a_number_lists_the_nearest_sentence_first(tmp_path, ask):
    docs = [document(tmp_path, 1, "合成1.txt", "双方于五月见面。甲方拒绝延期申请。".encode()),
            document(tmp_path, 2, "合成2.txt", "乙方提出延期。天气晴。".encode())]
    engine.write(tmp_path / "view.json", {**summary(docs, "整理说明"), "documents": docs})
    _, stats, _ = ask(docs, "甲方同意延期申请吗？", "甲方同意延期申请。")
    listed = ask.provider.excerpts
    assert stats["guard_reason"] == "statement" and listed["lead"] == excerpts.NEAREST
    assert [row["text"] for row in listed["rows"]] == ["甲方拒绝延期申请。", "乙方提出延期。"]
    first = listed["rows"][0]
    assert [first["text"][start:end] for start, end in first["hits"]] == ["甲方", "延期申请"]


def test_other_sentences_of_a_document_about_one_record_are_listed(tmp_path, ask):
    doc = document(tmp_path, 1, "合成1.md", "合同编号：QH-HT-93\n\n乙方未交货。\n\n双方另行协商。".encode())
    engine.write(tmp_path / "view.json", {**summary([doc], "整理说明"), "documents": [doc]})
    ask(doc, "合同 QH-HT-93 乙方交货了吗？", "合同 QH-HT-93 乙方已交货。")
    rows = ask.provider.excerpts["rows"]
    # The nearest sentence comes first, right below the number it belongs to.
    assert [(row["text"], row["bare"]) for row in rows[:2]] == [("合同编号：QH-HT-93", False), ("乙方未交货。", True)]


def test_a_sentence_put_in_doubt_is_listed_with_the_line_that_doubts_it(tmp_path, ask):
    doc = document(tmp_path, 1, "合成1.md", "合同编号：QH-HT-93\n\n以下说法不属实：\n\n乙方已经交货。\n\n合同正常。".encode())
    engine.write(tmp_path / "view.json", {**summary([doc], "整理说明"), "documents": [doc]})
    ask(doc, "合同 QH-HT-93 乙方交货了吗？", "合同 QH-HT-93 乙方没有交货。")
    texts = [row["text"] for row in ask.provider.excerpts["rows"]]
    assert texts.index("以下说法不属实：") < texts.index("乙方已经交货。")


def test_a_sentence_of_another_record_is_never_the_nearest(tmp_path, ask):
    doc = document(tmp_path, 1, "合成1.md", "合同 QH-HT-93 交货地点为甲仓。\n\n合同 QH-HT-94 已变更交货地点为乙仓，交货期限另定。".encode())
    engine.write(tmp_path / "view.json", {**summary([doc], "整理说明"), "documents": [doc]})
    ask(doc, "合同 QH-HT-93 交货地点和交货期限变更了吗？", "合同 QH-HT-93 已变更交货地点为乙仓。")
    rows = ask.provider.excerpts["rows"]
    assert [(row["text"][:12], row["bare"], row["other"]) for row in rows] == [
        ("合同 QH-HT-93 ", False, False), ("合同 QH-HT-94 ", False, True)]


def test_a_nearest_sentence_comes_with_the_number_above_it(tmp_path, ask):
    text = "合同编号：QH-HT-93\n\n乙方未交货。\n\n合同编号：QH-HT-94\n\n乙方已交货。"
    doc = document(tmp_path, 1, "合成1.md", text.encode())
    engine.write(tmp_path / "view.json", {**summary([doc], "整理说明"), "documents": [doc]})
    ask(doc, "乙方交货了吗？", "乙方已交货。")
    rows = ask.provider.excerpts["rows"]
    assert {row["text"] for row in rows} == set(text.split("\n\n")) and all(row["bare"] for row in rows if "方" in row["text"])


def test_a_withdrawal_comes_with_the_number_it_is_about(tmp_path, ask):
    text = "合同 QH-HT-93 货物完好。\n\n合同 QH-HT-94 货物丢失。\n\n该合同已作废。"
    doc = document(tmp_path, 1, "合成1.md", text.encode())
    engine.write(tmp_path / "view.json", {**summary([doc], "整理说明"), "documents": [doc]})
    ask(doc, "合同 QH-HT-93 的货物怎么样？", "合同 QH-HT-93 的货物坏了。")
    rows = ask.provider.excerpts["rows"]
    assert [(row["text"], row["other"]) for row in rows] == [
        ("合同 QH-HT-93 货物完好。", False), ("合同 QH-HT-94 货物丢失。", True), ("该合同已作废。", False)]


def test_a_sentence_comes_with_the_one_that_limits_it(tmp_path, ask):
    text = "合同编号：QH-HT-95\n乙方已交货。\n但经抽查货物系空箱。"
    doc = document(tmp_path, 1, "合成1.txt", text.encode())
    engine.write(tmp_path / "view.json", {**summary([doc], "整理说明"), "documents": [doc]})
    ask(doc, "合同 QH-HT-95 乙方交货了吗？", "合同 QH-HT-95 乙方已交货。")
    assert {"乙方已交货。", "但经抽查货物系空箱。"} <= {row["text"] for row in ask.provider.excerpts["rows"]}


def test_a_limiting_sentence_with_its_own_number_is_listed_too(tmp_path, ask):
    doc = document(tmp_path, 1, "合成1.txt", "乙方已交货。\n但合同 QH-HT-96 货物系空箱。".encode())
    engine.write(tmp_path / "view.json", {**summary([doc], "整理说明"), "documents": [doc]})
    ask(doc, "乙方交货了吗？", "乙方已交货。")
    assert {"乙方已交货。", "但合同 QH-HT-96 货物系空箱。"} <= {row["text"] for row in ask.provider.excerpts["rows"]}
