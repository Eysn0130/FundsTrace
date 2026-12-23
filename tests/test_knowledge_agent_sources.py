"""Only an original cited at the correct part can support a fact delivered to the user."""
import json
from types import SimpleNamespace

import pytest

from app.services.knowledge import agent, engine, review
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

    def run(doc, question, answer):
        pages = []

        def respond(*args, **kwargs):
            provider.calls.append(dict(role="dsh", tools=["read_wiki"], tool_replies=1))
            return SimpleNamespace(returncode=0, stdout=answer.encode())

        def begin(rows):
            pages.extend(rows)
            return 0

        provider = SimpleNamespace(model="synthetic", dsh_key="synthetic", port=9, calls=[], start_question=begin,
                                   tool_evidence=[_reply(doc, doc["chunks"][-1])])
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


@pytest.mark.parametrize(("number", "found"), [("QH-HT-93", True), ("QH-ZZ-99", False)])
def test_an_original_the_search_missed_is_listed_instead_of_reported_absent(tmp_path, ask, number, found):
    doc = document(tmp_path, 1, "合同.txt", ("合同 QH-HT-93 价款为 90.00 元。\n" + "合成占位。\n" * 800 + "尾页。").encode())
    engine.write(tmp_path / "view.json", summary([doc], "整理说明"))
    response, stats, _ = ask(doc, f"合同 {number} 的价款是多少？", "没有找到。")
    assert stats["source_guard"] and stats["guard_reason"] == "identifier_not_in_retrieved_chunks"
    assert ("没有检索到" in response) == found and stats.get("excerpts") == (1 if found else None)
