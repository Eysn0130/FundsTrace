"""A saved Wiki link must survive publication without changing evidence or table columns."""
import json
import re
import subprocess

import pytest
from knowledge_fixtures import document
from test_knowledge_history_preview import reopen, switch
from test_knowledge_service import bind, kb
from test_knowledge_wiki_edit import HEAD, change, desk, post, publish, reader_assets, row

from app.services.knowledge import engine, lookup, paths, review, wiki_links


def rebind(desk):
    client, window, _, raw = desk
    for name in ("view.json", "data/native.json"):
        engine.write(paths.case_root("7") / HEAD / name, raw)
    return bind(client, window, request=3).json()


def exports(client, current):
    reader_assets()
    root = paths.case_root("7")
    markdown = post(client, current, "export")
    reader = post(client, current, "export", reader=True)
    assert markdown.status_code == reader.status_code == 200, (markdown.text, reader.text)
    folder = root / markdown.json()["folder"]
    files = engine.read(folder / "manifest.json")["pages"]
    html = (root / reader.json()["folder"]).read_text("utf8")
    view = json.loads(re.search(r'<script id="snapshot" type="application/json">(.*?)</script>', html)[1])["views"][0]
    expected = len(current["view"]["pages"])
    assert len(files) == len(view["pages"]) == current["history"][-1]["pages"] == expected
    assert (markdown.json()["count"], reader.json()["count"]) == (expected, expected)
    assert reader.json()["files"] == len(view["documents"])
    events = (paths.knowledge_root() / "events.jsonl").read_text("utf8").splitlines()
    assert [(e["event"], e["files"]) for e in map(json.loads, events[-2:])] == [
        ("exported", expected), ("exported_reader", expected)]
    return {name: (folder / name).read_text("utf8") for name in files}, {"view": view}


def test_export_counts_exclude_draft_after_restore(desk):
    client, _, current, raw = desk
    assert len(exports(client, current)[0]) == 4
    raw["pages"][-1]["status"] = "draft"
    current = rebind(desk)

    def check(book):
        files, reader = exports(client, book)
        assert len(files) == 3 and all("关联页" not in name for name in files)
        assert "other" not in {p["id"] for p in reader["view"]["pages"]}

    check(current)
    check(switch(client, switch(client, current, "rollback"), "restore"))


def test_markdown_links_preserve_gfm_cells_and_targets(desk, request):
    client, _, _, raw = desk
    source = document(paths.case_root("7") / HEAD, 3, "清单.txt", "合同001金额100元。合同002金额900元。".encode())
    raw["documents"].append(source)
    raw["pages"][-1].update(source_refs=[source["id"]], chunk_refs=[source["chunks"][0]["id"]])
    before = rebind(desk)
    text = r"""相关 [[知识目录]]

| 相关条目 | 合同编号 | 金额（元） |
| --- | --- | ---: |
| [[知识目录]] | 001 | 100 |
| [[知识目录\|目录]] | 002 | 900 |

合同编号 | 金额（元） | 相关条目
- | -: | -
001 | 100 | [[知识目录]]
002 | 900 | [[知识目录]]"""
    saved = publish(client, before, **change(before, text, "other"))
    client, cold = reopen(client, request)
    files, reader = exports(client, cold)
    assert row(reader, "other")["content"] == row(saved, "other")["content"]
    stem = next(name[:-3] for name in files if name.startswith("知识目录-"))
    body = next(value for name, value in files.items() if name.startswith("关联页-"))
    assert f"相关 [[{stem}|知识目录]]" in body
    refs = [m[1].replace(r"\|", "|") for m in wiki_links.links(body)]
    assert refs == [stem + "|" + label for label in ("知识目录", "知识目录", "目录", "知识目录", "知识目录")]
    # Run the actual exported text directly through the pinned GFM parser, without the reader's shieldPipes.
    script = """
        const marked = require('./static/knowledge/marked.umd.js')
        const tables = marked.lexer(require('node:fs').readFileSync(0, 'utf8'), {gfm:true})
          .filter(t => t.type === 'table').map(t => [t.header,...t.rows].map(row => row.map(c => c.text)))
        console.log(JSON.stringify(tables))
    """
    tables = json.loads(subprocess.check_output(["node", "-e", script], input=body.encode()))
    link = f"[[{stem}|知识目录]]"
    assert tables == [
        [["相关条目", "合同编号", "金额（元）"], [link, "001", "100"], [f"[[{stem}|目录]]", "002", "900"]],
        [["合同编号", "金额（元）", "相关条目"], ["001", "100", link], ["002", "900", link]]]


def test_cross_document_summary_menu_link_round_trips_without_granting_evidence(desk, request):
    client, _, before, _ = desk
    caption = "退款办理指引.md · 摘要"
    draft = change(before, f"整理说明[[{caption}]]", "other")
    assert post(client, before, "draft", draft=draft, request=2, stamp=1).status_code == 200
    saved = publish(client, before, **draft)
    client, cold = reopen(client, request)
    original = publish(client, cold, wiki=True, id="other", version=2, restore=1)
    assert not row(original, "other")["out_links"] and not row(original)["in_links"]
    restored = publish(client, original, wiki=True, id="other", version=3, restore=2)
    files, reader = exports(client, restored)
    assert any(f"|{caption}]]" in value for name, value in files.items() if name.startswith("关联页-"))
    for book in (saved, cold, restored, reader):
        topic = row(book, "other")
        assert topic["content"] == f"整理说明[[guide|{caption}]]"
        assert topic["source_refs"] == row(before, "other")["source_refs"]
        assert topic["out_links"] == ["guide"] and row(book)["in_links"] == ["Topic"]
        assert {"source": "Topic", "target": "guide"} in book["view"]["graph"]["edges"]
    assert lookup.wiki_page("7", "Topic")["content"] == "整理说明"


@pytest.mark.parametrize("text", [
    "[[guide|退款已到账]]",
    "[[guide|申请金额900元]]",
    "[[guide|退款办理指引.md · 摘要 2]]",
    "[[guide|青禾补充登记.txt · 摘要]]",
    "[[guide|退款办理指引.md · 摘要]] 文件编号 QH-GD-11。",
    "登记编号 QH-RX-739，来源：[[退款办理指引.md · 摘要]]",
    "| 登记编号 | 资料来源 |\n| --- | --- |\n| QH-RX-739 | [[退款办理指引.md · 摘要]] |",
])
def test_summary_navigation_cannot_supply_or_relabel_facts(desk, text):
    client, _, current, _ = desk
    result = post(client, current, "note", **change(current, text, "other"))
    assert result.status_code == 400 and "原件" in result.json()["detail"]


def test_summary_in_related_column_preserves_the_row_and_custom_labels_still_work(desk):
    client, _, before, _ = desk
    text = """参见 [[guide|申请指引]]。

| 登记编号 | 关联条目 |
| --- | --- |
| QH-RX-739 | [[退款办理指引.md · 摘要]] |"""
    published = publish(client, before, **change(before, text, "other"))
    assert row(published, "other")["content"] == text.replace("[[退款", "[[guide|退款")


@pytest.mark.parametrize("prefix,number,held", [
    ("相关条目", 2, False),
    ("相关条目 ", 1, True),
    ("合同001金额100元，来源：", 2, True),
    ("合同002金额900元，来源：", 2, False),
])
def test_stored_link_to_a_later_summary_is_bound_to_its_section(desk, prefix, number, held):
    client, _, _, raw = desk
    source = "合同001金额100元。" + "占位。" * 1250 + "合同002金额900元。"
    doc = document(paths.case_root("7") / HEAD, 3, "分段.txt", source.encode())
    raw["documents"].append(doc)
    first, second = doc["chunks"]
    topic = raw["pages"].pop()
    origin = second if prefix.startswith("合同002") else first
    topic.update(source_refs=[origin["knowledge_id"]], chunk_refs=[origin["id"]])
    raw["pages"].insert(0, topic)
    guide = raw["pages"][1]
    guide.update(content="合同002金额900元。", source_refs=[second["knowledge_id"]], chunk_refs=[second["id"]])
    text = f"{prefix}[[guide|分段.txt · 摘要 {number}]]"
    raw["page_edits"] = {"other": dict(base=review.page_base(topic, raw), version=2, content=text,
                                       targets={"guide": "p-guide"}, updated_at="2026-12-18T00:00:00+00:00")}
    current = rebind(desk)
    assert row(current)["part"] == 2
    files, reader = exports(client, current)
    for book in (current, reader):
        assert row(book, "other")["content"] == ("整理说明" if held else text)
        assert row(book)["in_links"] == ([] if held else ["Topic"])
    markdown = next(value for name, value in files.items() if name.startswith("关联页-"))
    assert ("|分段.txt · 摘要" in markdown) is not held
