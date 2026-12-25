"""Published Wiki revisions through the desk HTTP routes, with an immutable synthetic engine."""
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from knowledge_fixtures import DRAFT, document, edition, page
from original_fixtures import overwrite
from test_knowledge_service import P, Models, bind, kb, opened, wait

from app import paths as app_paths
from app.services.knowledge import engine, library, lookup, paths, review, routes, service

HEAD = "edition-aaaaaaaaaaaa"
EDIT = "补充整理顺序，参见 [[关联页]]。"


class FrozenEngine:
    """Only the cold read API. A native PUT, revert or page creation must fail."""
    def __init__(self, folder, executable):
        self.root = folder
        self.view = engine.read(folder / "data" / "native.json")

    def start(self, *args, **kwargs):
        pass

    def close(self):
        pass

    def pages(self):
        return self.view["pages"]

    def wiki(self, path):
        assert path.startswith("graph?")
        return self.view["graph"]

    def original(self, key):
        return self.api(f"/chunks/{key}?")[0]["content"].encode()

    def api(self, path):
        if path == "/knowledge-bases/syn":
            return {"id": "syn"}
        for doc in self.view["documents"]:
            for part in doc.get("parts") or [doc]:
                if path.startswith("/chunks/" + part["id"] + "?"):
                    return [dict(chunk, knowledge_base_id="syn") for chunk in doc["chunks"]
                            if chunk.get("knowledge_id", doc["id"]) == part["id"]]
        raise AssertionError(path)


def tools(_):
    return {"tools": [{"name": name} for name in
                      ("read_document", "search_knowledge", "wiki_read_page", "wiki_search")]}


def run_worker():
    from app.services.knowledge import worker
    app_paths.DATA_DIR = Path(sys.argv[1])
    library.WeKnora, engine.mcp = FrozenEngine, tools
    worker.main()


@pytest.fixture
def desk(kb, monkeypatch):
    def spawn(payload):
        command = [sys.executable, "-c", "import sys; sys.path.insert(0, 'tests'); "
                   "from test_knowledge_wiki_edit import run_worker; run_worker()", str(app_paths.DATA_DIR)]
        proc = subprocess.Popen(command, cwd=app_paths.ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                start_new_session=True)
        proc.stdin.write(json.dumps(payload).encode())
        proc.stdin.close()
        return proc

    monkeypatch.setattr(service, "spawn_worker", spawn)
    monkeypatch.setattr(library, "WeKnora", FrozenEngine)
    monkeypatch.setattr(engine, "mcp", tools)
    window, _ = opened(kb)
    root = paths.case_root("7")
    raw = edition(root, HEAD)
    other = page("other", "Topic", "关联页", "concept", "整理说明", ["doc-2-1|x"], ["chunk-2-1"])
    raw["pages"].append(other)
    raw["graph"]["nodes"].append({"slug": "Topic"})
    raw["graph"]["edges"].append({"source": "claim", "target": "Topic"})
    folder = root / HEAD
    (folder / "data").mkdir()
    with closing(sqlite3.connect(folder / "data/weknora.db")) as db:
        db.execute("CREATE TABLE task_pending_ops(scope_id, task_type)")
    engine.write(folder / "binding.json", {"kb": "syn"})
    engine.write(folder / "view.json", raw)
    engine.write(folder / "data/native.json", raw)
    library.activate(root, library.state(root), HEAD)
    current = bind(kb, window, request=2).json()
    return kb, window, current, raw


def post(client, bound, path, **fields):
    return client.post(P + "/" + path, json={"case": "7", "scope": "case", "session": bound["session"],
                                              "page_binding": bound["page_binding"], "seq": bound["seq"], **fields})


def row(bound, key="p-guide"):
    return next(p for p in bound["view"]["pages"] if p["id"] == key)


def change(bound, text=EDIT, key="p-guide"):
    p = row(bound, key)
    return dict(wiki=True, id=p["id"], version=p["version"], title=p["title"], aliases=[], content=text)


def publish(kb, bound, **data):
    response = post(kb, bound, "note", **data)
    assert response.status_code == 200, response.text
    done = wait(kb, bound, lambda task: not task["busy"])
    assert done["event"] == "published", done
    return {**bound, **done["manifest"]}


def test_edit_and_restore_just_one_page(desk):
    kb, window, before, raw = desk
    original = row(before)
    stale = lookup.bind("7")
    edited = publish(kb, before, **change(before))
    current = row(edited)
    assert current["edited"] and current["version"] == 2
    assert current["content"] == EDIT.replace("关联页", "Topic|关联页")
    assert current["out_links"] == ["Topic"] and row(edited, "other")["in_links"] == ["guide"]
    assert {(e["source"], e["target"]) for e in edited["view"]["graph"]["edges"]} == {
        ("guide", "Topic"), ("claim", "Topic")}
    for key in ("id", "slug", "title", "source_refs", "chunk_refs", "anchors"):
        assert current[key] == original[key]
    assert not current.get("manual") and "page_edits" not in edited["view"]
    assert row(edited, "p-claim")["pending"]
    with pytest.raises(lookup.Unavailable):
        lookup.wiki_page("7", "guide", binding=stale)
    assert lookup.wiki_page("7", "guide")["content"] == original["content"]
    assert "guide" not in lookup.wiki_page("7", "Topic")["in_links"]
    assert post(kb, before, "note", **change(before)).status_code == 409
    assert post(kb, edited, "note", **change(before)).status_code >= 400
    root = paths.case_root("7")
    assert library.snapshot(root, library.state(root)["head"])["pages"] == raw["pages"]

    both = publish(kb, edited, **change(edited, "保留这页修订", "other"))
    history = post(kb, both, "versions", id="p-guide").json()["versions"]
    assert [v["version"] for v in history] == [2, 1]
    assert history[1]["content"] == original["content"] and history[1]["restorable"]
    restored = publish(kb, both, wiki=True, id="p-guide", version=2, restore=1)
    assert row(restored)["version"] == 3 and row(restored)["content"] == original["content"]
    assert not row(restored).get("edited") and row(restored, "other")["content"] == "保留这页修订"
    assert not row(restored, "other")["in_links"] and restored["view"]["graph"] == before["view"]["graph"]
    assert restored["view"]["documents"] == before["view"]["documents"]
    assert row(bind(kb, window, request=3).json()) == row(restored)


def test_draft_is_private_and_requires_current_case_scope_and_page_binding(desk):
    kb, window, before, _ = desk
    value = change(before, "未发布内容")
    assert post(kb, before, "draft", draft=value, request=2, stamp=1).status_code == 200
    again = bind(kb, window, request=3).json()
    assert again["draft"] == value and "未发布内容" not in json.dumps(again["view"], ensure_ascii=False)
    assert "未发布内容" not in lookup.wiki_page("7", "guide")["content"]
    assert post(kb, before, "note", **value).status_code == 409
    assert post(kb, before, "draft", draft=None, request=3, stamp=2).status_code == 409
    assert post(kb, again, "note", **change(again, key="other")).status_code == 409
    assert post(kb, again, "note", **change(again, "不同的草稿")).status_code == 409
    assert post(kb, again, "versions", id="p-guide", scope="general").status_code == 409
    assert post(kb, again, "note", **value, seq=True).status_code == 409
    other = bind(kb, window, case="8", generation=1, request=4).json()
    assert not other["draft"] and not other["view"]["pages"]
    current = bind(kb, window, generation=2, request=5).json()
    assert post(kb, again, "note", **value).status_code == 409
    assert post(kb, again, "versions", id="p-guide").status_code == 409
    assert current["draft"] == value
    saved = publish(kb, current, **value)
    assert saved["draft"] is None and row(saved)["content"] == "未发布内容"


def test_unverified_and_unpublished_content_cannot_be_promoted(desk):
    kb, window, before, raw = desk
    for key in ("p-index", "p-claim"):
        data = change(before, key=key)
        assert post(kb, before, "draft", request=2, stamp=1, draft=data).status_code == 400
        assert post(kb, before, "note", **data).status_code == 400
    for text in ("退款已到账。", "应付金额 900 元。", "[[guide]]", "[[不存在]]", "[[关联页|金额 900 元]]",
                 "[[关联页|金额 900 元|摘录]]"):
        assert post(kb, before, "note", **change(before, text)).status_code == 400
    for patch in ({"title": "修改原稿"}, {"aliases": ["改名"]}, {"version": True}, {"wiki": False},
                  {"restore": 1}, {"restore": True}, {"id": None}):
        assert post(kb, before, "note", **{**change(before), **patch}).status_code == 400
    assert post(kb, before, "review", id="p-claim", resolved=True).status_code == 200
    status = wait(kb, before, lambda task: not task["busy"])
    assert status["event"] == "published"
    reviewed = {**before, **status["manifest"]}
    assert row(reviewed, "p-claim")["reviewed"]
    assert post(kb, reviewed, "note", **change(reviewed, key="p-claim")).status_code == 400
    root = paths.case_root("7")
    raw["pages"][0]["status"] = "draft"
    engine.write(root / library.state(root)["head"] / "view.json", raw)
    hidden = bind(kb, window, request=3).json()
    assert "p-guide" not in [p["id"] for p in hidden["view"]["pages"]]
    assert post(kb, hidden, "versions", id="p-guide").status_code == 404
    assert post(kb, hidden, "note", **change(before)).status_code == 400


def test_undo_fork_reopen_and_failed_cold_check(desk):
    kb, window, initial, _ = desk
    first = publish(kb, initial, **change(initial))
    second = publish(kb, first, **change(first, "原分支第二次修订"))
    assert not row(second)["out_links"] and not row(second, "other")["in_links"]
    assert second["history"][-1]["edges"] == 1 and first["history"][-1]["edges"] == 2
    undone = {**second, **post(kb, second, "rollback", steps=1).json()}
    assert row(undone) == row(first)
    redone = {**undone, **post(kb, undone, "restore").json()}
    assert row(redone) == row(second)
    assert post(kb, second, "note", **change(second, "迟到写入")).status_code == 409
    reverted = {**redone, **post(kb, redone, "rollback", steps=1).json()}
    fork = publish(kb, reverted, **change(reverted, "新分支第二次修订"))
    assert row(fork)["version"] == 3
    assert "原分支" not in post(kb, fork, "versions", id="p-guide").text
    chosen = {**fork, **post(kb, fork, "branch", number=fork["branches"][0]["number"]).json()}
    assert row(chosen) == row(second)
    restored = publish(kb, chosen, wiki=True, id="p-guide", version=3, restore=2, content="伪造恢复正文")
    assert row(restored)["content"] == row(first)["content"] and row(restored)["version"] == 4
    root = paths.case_root("7")
    pointer = library.state(root)
    native = root / pointer["head"] / "data/native.json"
    damaged = engine.read(native)
    damaged["pages"][0]["id"] = "different"
    engine.write(native, damaged)
    assert post(kb, restored, "note", **change(restored, "不能写入")).status_code == 200
    assert wait(kb, restored, lambda task: not task["busy"])["event"] == "failed"
    assert library.state(root) == pointer
    assert row(bind(kb, window, request=3).json()) == row(restored)


def reader_assets():
    assets = paths.web_assets()
    for name in ("marked.umd.js", "MARKED-LICENSE"):
        (assets / name).write_bytes((app_paths.ROOT / "static/knowledge" / name).read_bytes())
    for name in ("reader.js", "reader.css", "inter.woff2", "THIRD_PARTY_NOTICES.txt"):
        (assets / name).write_bytes(b"synthetic")


def test_offline_reader_and_markdown_use_revised_page_and_original_provenance(desk):
    kb, _, initial, raw = desk
    edited = publish(kb, initial, **change(initial))
    root = paths.case_root("7")
    reader_assets()
    assert post(kb, edited, "draft", draft=change(edited, "未发布草稿"), request=2, stamp=1).status_code == 200
    markdown = root / post(kb, edited, "export").json()["folder"]
    manifest = engine.read(markdown / "manifest.json")
    exported = [p.read_text("utf8") for p in markdown.glob("*.md")]
    text = next(t for t in exported if "补充整理顺序" in t)
    assert "status: user-revised" in text and "提炼原稿出处" in text and raw["documents"][0]["sha256"] in text
    assert "page_version: 2" in text
    assert re.search(r"\[\[关联页-[0-9a-f]+\|关联页\]\]", text)
    assert len(manifest["pages"]) == 4 and manifest["unlinked"] == 0
    html = (root / post(kb, edited, "export", reader=True).json()["folder"]).read_text("utf8")
    snapshot = json.loads(re.search(r'<script id="snapshot" type="application/json">(.*?)</script>', html)[1])
    reader = {"view": snapshot["views"][0]}
    for key in ("content", "source_refs", "anchors", "edited", "version", "out_links"):
        assert row(reader)[key] == row(edited)[key]
    assert row(reader, "other")["in_links"] == ["guide"]
    assert reader["view"]["graph"] == edited["view"]["graph"]
    assert "editable" not in row(reader) and "draft" not in row(reader, "p-claim")
    for forbidden in ("未发布草稿", DRAFT, raw["pages"][0]["content"]):
        assert forbidden not in html and all(forbidden not in t for t in exported)


def test_reopen_and_restore_original_even_when_user_typed_the_same_words(desk):
    kb, _, before, _ = desk
    edited = publish(kb, before, **change(before))
    same_text = publish(kb, edited, **change(edited, row(before)["content"]))
    assert row(same_text)["edited"]
    earlier = post(kb, same_text, "versions", id="p-guide").json()["versions"][-1]
    assert earlier["restorable"] and earlier["version"] == 1
    restored = publish(kb, same_text, wiki=True, id="p-guide", version=3, restore=1)
    assert not row(restored).get("edited")
    assert restored["view"]["graph"] == before["view"]["graph"]
    kb.service.close()
    fresh = service.KnowledgeService(kb.service.engine, Models(), kb.service.case_lookup)
    try:
        window = re.fullmatch(r'window\.FTKB="([0-9a-f]{32})";', fresh.open_page())[1]
        bound = fresh.bind({"window": window, "generation": 0, "request": 1, "case": "7"})
        assert row(bound) == row(restored)
        assert bound["draft_context"] != restored["draft_context"]
        entries = fresh.versions({"case": "7", "scope": "case", "session": bound["session"], "seq": bound["seq"],
                                  "page_binding": bound["page_binding"], "id": "p-guide"})["versions"]
        assert [e["version"] for e in entries] == [4, 3, 2, 1]
        assert entries[2]["content"] == row(edited)["content"]
    finally:
        fresh.close()


def test_isolated_node_and_shared_source_survive_body_link_change(desk):
    kb, window, _, raw = desk
    folder = paths.case_root("7") / HEAD
    guide, _, _, topic = raw["pages"]
    guide.update(content="参照 [[Topic|关联页]]", out_links=["Topic"])
    topic.update(in_links=["guide"], source_refs=guide["source_refs"], chunk_refs=guide["chunk_refs"])
    raw["graph"]["edges"] = [{"source": "guide", "target": "Topic"}]
    # The overview did not include the isolated index node.
    raw["graph"]["nodes"] = [n for n in raw["graph"]["nodes"] if n["slug"] != "index"]
    for path in ("view.json", "data/native.json"):
        engine.write(folder / path, raw)
    before = bind(kb, window, request=3).json()
    edited = publish(kb, before, **change(before, "参照 [[知识目录]]"))
    assert row(edited)["out_links"] == ["index"] and row(edited, "p-index")["in_links"] == ["guide"]
    assert row(edited, "other")["in_links"] == []
    graph = edited["view"]["graph"]
    assert {node["slug"] for node in graph["nodes"]} == {"guide", "claim", "Topic", "index"}
    assert graph["edges"] == [{"source": "guide", "target": "Topic"}, {"source": "guide", "target": "index"}]
    restored = publish(kb, edited, wiki=True, id="p-guide", version=2, restore=1)
    assert restored["view"]["graph"] == raw["graph"] and row(restored, "other")["in_links"] == ["guide"]


ORIGINAL = "合同001金额100元。"
OLD_EDIT = "合同001金额*900*元。旧修订专词 [[Topic|关联页]]"


def old_edition(desk, original=ORIGINAL, content=OLD_EDIT):
    """The stored revision format predates checks on amounts inside Markdown emphasis."""
    _, _, _, raw = desk
    root = paths.case_root("7")
    source = "合同001金额100元。合同002金额900元。"
    raw["documents"][0] = document(root / HEAD, 1, "清单.txt", source.encode())
    guide = raw["pages"][0]
    guide.update(title="清单摘要", content=original)
    for name in ("view.json", "data/native.json"):
        engine.write(root / HEAD / name, raw)
    before = library.state(root)
    head, folder = library.stage(root, HEAD)
    edit = dict(base=review.page_base(guide, raw), version=2, content=content, targets={"Topic": "other"},
                updated_at="2026-12-18T00:00:00+00:00")
    change = dict(kind="wiki_edit", id=guide["id"], title=guide["title"], version=2, restored=None)
    engine.write(folder / "view.json", dict(raw, page_edits={guide["id"]: edit}, desk_edges=2, change=change))
    library.activate(root, before, head)
    return folder


def test_cold_reopen_after_stricter_amount_check_and_restore_from_page_history(desk):
    client, _, _, raw = desk
    folder = old_edition(desk)
    saved = (folder / "view.json").read_bytes()
    client.service.close()
    fresh = service.KnowledgeService(client.service.engine, Models(), client.service.case_lookup)
    try:
        app = FastAPI()
        routes.mount_entry(app)
        routes.attach(app, fresh)
        app.state.knowledge = fresh
        client = TestClient(app)
        window, current = opened(client)
        guide = row(current)
        assert guide["version"] == 2 and guide["editable"] and not guide.get("edited")
        assert guide["content"] == ORIGINAL and not guide["out_links"] and not row(current, "other")["in_links"]
        assert current["view"]["graph"] == raw["graph"]
        assert current["history"][-1]["edges"] == len(raw["graph"]["edges"])
        assert "旧修订专词" not in json.dumps(current, ensure_ascii=False)
        assert lookup.wiki_page("7", "guide")["content"] == ORIGINAL
        assert "清单摘要" in row(current, "p-index")["content"]
        assert row(current, "p-claim")["pending"]

        # Another page can still use autosave, publish and read its history.
        other = change(current, "另一页独立修订", "other")
        assert post(client, current, "draft", draft=other, request=1, stamp=1).status_code == 200
        both = publish(client, current, **other)
        assert post(client, both, "versions", id="other").json()["versions"][1]["restorable"]
        history = post(client, both, "versions", id="p-guide").json()["versions"]
        assert [v["version"] for v in history] == [2, 1]
        assert history[0]["pending"] and "核对" in history[0]["content"]
        assert history[1]["content"] == ORIGINAL and history[1]["restorable"]
        assert "旧修订专词" not in str(history)
        refused = post(client, both, "note", **change(both, OLD_EDIT))
        assert refused.status_code == 400 and "原件" in refused.json()["detail"]

        restored = publish(client, both, wiki=True, id="p-guide", version=2, restore=1)
        assert row(restored)["version"] == 3 and row(restored)["content"] == ORIGINAL
        assert not row(restored).get("edited") and row(restored, "other")["content"] == other["content"]
        assert restored["view"]["documents"] == current["view"]["documents"]
        assert post(client, restored, "note", wiki=True, id="p-guide", version=3, restore=2).status_code == 400
        history = post(client, restored, "versions", id="p-guide").json()["versions"]
        assert [v["version"] for v in history] == [3, 2, 1]
        assert not history[1].get("restorable") and "旧修订专词" not in str(history)
        assert row(bind(client, window, request=2).json()) == row(restored)
        assert (folder / "view.json").read_bytes() == saved
    finally:
        fresh.close()


def test_old_revision_isolated_in_exports_and_library_undo(desk):
    client, window, _, raw = desk
    folder = old_edition(desk)
    response = bind(client, window, request=3)
    assert response.status_code == 200, response.text
    current = response.json()
    reader_assets()
    markdown = folder.parent / post(client, current, "export").json()["folder"]
    text = "\n".join(path.read_text("utf8") for path in markdown.glob("*.md"))
    html = (folder.parent / post(client, current, "export", reader=True).json()["folder"]).read_text("utf8")
    snapshot = json.loads(re.search(r'<script id="snapshot" type="application/json">(.*?)</script>', html)[1])
    reader = {"view": snapshot["views"][0]}
    assert row(reader)["content"] == ORIGINAL and ORIGINAL in text
    assert reader["view"]["graph"] == raw["graph"]
    for forbidden in ("合同001金额*900*元", "旧修订专词"):
        assert forbidden not in html and forbidden not in text
    fixed = publish(client, current, **change(current, "合同002金额900元。参照 [[关联页]]"))
    assert row(fixed)["edited"] and row(fixed, "other")["in_links"] == ["guide"]
    undone = {**fixed, **post(client, fixed, "rollback", steps=1).json()}
    assert row(undone) == row(current)
    assert row(post(client, undone, "restore").json()) == row(fixed)


def test_legacy_edit_never_promotes_a_newly_unverified_original(desk):
    client, window, _, _ = desk
    old_edition(desk, original="合同001金额*900*元。")
    response = bind(client, window, request=3)
    assert response.status_code == 200, response.text
    current = response.json()
    guide = row(current)
    assert guide["version"] == 2 and guide["excerpt"] and guide["pending"] and not guide.get("editable")
    assert ORIGINAL in guide["content"] and "合同002金额900元。" in guide["content"]
    assert "旧修订专词" not in response.text
    assert lookup.wiki_page("7", "guide")["content"] == guide["content"]
    assert post(client, current, "note", wiki=True, id="p-guide", version=2, restore=1).status_code == 400
    assert post(client, current, "review", id="p-guide", resolved=True).status_code == 200
    done = wait(client, current, lambda task: not task["busy"])
    assert done["event"] == "published"
    resolved = row(done["manifest"])
    assert resolved["reviewed"] and resolved["content"] == guide["content"]


@pytest.mark.parametrize("supported", [False, True])
def test_legacy_link_to_a_newly_masked_title_keeps_its_identity(desk, supported):
    client, window, _, raw = desk
    raw["pages"][-1].update(title="合同001金额*900*元。", source_refs=["doc-1-1|x"], chunk_refs=["chunk-1-1"])
    old_edition(desk, content="合同002金额900元。[[Topic|关联页]]" if supported else OLD_EDIT)
    response = bind(client, window, request=3)
    assert response.status_code == 200, response.text
    current = response.json()
    target = row(current, "other")
    assert target["masked"] and "旧修订专词" not in response.text
    if supported:
        assert row(current)["content"] == f"合同002金额900元。[[{target['slug']}|关联页]]"
        assert row(current)["out_links"] == [target["slug"]] and target["in_links"] == ["guide"]
        original = publish(client, current, wiki=True, id="p-guide", version=2, restore=1)
        restored = publish(client, original, wiki=True, id="p-guide", version=3, restore=2)
        assert row(restored)["content"] == row(current)["content"]
    else:
        assert row(current)["content"] == ORIGINAL and not target["in_links"]


@pytest.mark.parametrize("damage", ["base", "targets", "version", "original"])
def test_invalid_revision_or_damaged_source_still_stops_reopen(desk, damage):
    client, window, _, _ = desk
    folder = old_edition(desk)
    view = engine.read(folder / "view.json")
    if damage == "original":
        overwrite(folder / "originals" / view["documents"][0]["sha256"], b"changed")
    else:
        view["page_edits"]["p-guide"][damage] = {"base": "changed", "targets": {"Topic": "wrong"}, "version": 1}[damage]
        engine.write(folder / "view.json", view)
    assert bind(client, window, request=3).status_code == 409
