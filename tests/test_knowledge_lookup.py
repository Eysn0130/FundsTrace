"""The background review's read-only lookups in a case's knowledge base: keyword search and wiki pages.

A synthetic edition with the engine's table shapes (WeKnora Lite v0.9.1 sqlite retriever); no engine, no model.
"""
from contextlib import nullcontext
from hashlib import sha256
import json
import socket
import sqlite3
import subprocess
from types import SimpleNamespace

import pytest

from app import paths as app_paths
from app.services.knowledge import library, lookup, materials, paths

KB = "kb-synthetic"
DOCS = [{"id": "doc-a", "name": "合同摘要.txt", "chunks": [
            {"id": "c1", "knowledge_id": "doc-a", "chunk_index": 0, "content": "预付款返还应与投资收益分开记账。"},
            {"id": "c2", "knowledge_id": "doc-a", "chunk_index": 1, "content": "quarterly report 2023"}]},
        {"id": "doc-b", "name": "说明.md", "chunks": [
            {"id": "c3", "knowledge_id": "doc-b", "chunk_index": 0, "content": "A股账户的交易记录另见附件。"}]}]
PAGES = [{"slug": "pre-payment", "title": "预付款返还", "content": "见 [[投资收益]]。", "out_links": ["investment"],
          "in_links": []},
         {"slug": "investment", "title": "投资收益", "content": "收益页", "out_links": [], "in_links": ["pre-payment"]}]


def _edition(tmp_path, monkeypatch, extra_rows=()):
    monkeypatch.setattr(app_paths, "DATA_DIR", (tmp_path / "data").resolve())
    root = paths.case_root("7")
    root.mkdir(parents=True)
    # The actual service's live case and session checks are exercised in test_knowledge_service.
    owner = SimpleNamespace(root=root, lock=nullcontext(), valid=lambda: True,
                            active={"scope": "case", "session": "test", "page_binding": "initial",
                                    "case": {"created_at": "synthetic"}})
    monkeypatch.setattr(lookup, "owners", {paths.knowledge_root(): owner})
    head = "edition-0123456789ab"
    folder = root / head
    (folder / "data").mkdir(parents=True)
    library.write(root / "current.json", {"format": paths.FORMAT, "head": head, "sequence": 1, "lineage": [head]})
    library.write(folder / "binding.json", {"kb": KB, "mcp": "/mcp/x"})
    docs = []
    for doc in DOCS:
        data = "\n".join(c["content"] for c in doc["chunks"]).encode()
        digest = sha256(data).hexdigest()
        materials.save_original(folder, digest, data)
        docs.append({**doc, "sha256": digest})
    pages = [{**p, "id": p["slug"], "page_type": "summary", "status": "published", "source_refs": ["doc-a"]}
             for p in PAGES] if docs else []
    library.write(folder / "view.json", {"documents": docs, "pages": pages, "graph": {"nodes": [], "edges": []}})
    db = sqlite3.connect(folder / "data/weknora.db")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE lite_embeddings (id INTEGER PRIMARY KEY, source_id TEXT, source_type INTEGER, "
               "chunk_id TEXT, knowledge_id TEXT, knowledge_base_id TEXT, tag_id TEXT, content TEXT, is_enabled INTEGER)")
    # The engine's own statement (repository.go initFTS5).
    db.execute("""CREATE VIRTUAL TABLE lite_embeddings_fts USING fts5(
        content, source_id, chunk_id, knowledge_id, knowledge_base_id,
        content='', contentless_delete=1, tokenize='unicode61')""")
    # As the engine indexes a chunk (buildKnowledgeIndexContent): its document's title, then the text.
    rows = [(c["id"], d["id"], KB, d["name"] + "\n" + c["content"], 1) for d in DOCS for c in d["chunks"]]
    rows += list(extra_rows)
    for rowid, (chunk, document, kb, text, enabled) in enumerate(rows, 1):
        db.execute("INSERT INTO lite_embeddings VALUES (?, ?, 0, ?, ?, ?, '', ?, ?)",
                   (rowid, chunk, chunk, document, kb, text, enabled))
        db.execute("INSERT INTO lite_embeddings_fts(rowid, content, source_id, chunk_id, knowledge_id, "
                   "knowledge_base_id) VALUES (?, ?, ?, ?, ?, ?)",
                   (rowid, " ".join(lookup._bigrams(text)), chunk, chunk, document, kb))
    db.commit()
    db.close()
    return folder


def test_the_query_is_the_engines():
    # The engine's own cases (fts_query_test.go TestSanitizeFTS5QueryScopesToContent).
    assert lookup.fts_query("2023") == 'content : ("2023")'
    assert lookup.fts_query('say"hi"') == 'content : ("say" OR "hi")'
    assert lookup.fts_query("A股") == 'content : ("A" OR "股"*)'
    assert lookup.fts_query("   ") == ""
    for query in ["", '"', "...", "!!!", "*", "-", "😃", "，。！？"]:
        assert lookup.fts_query(query) == ""
    assert lookup.fts_query("退款收益") == 'content : ("退款" OR "款收" OR "收益")'


def test_search_finds_chunks_of_the_published_edition_only(tmp_path, monkeypatch):
    _edition(tmp_path, monkeypatch, extra_rows=[
        ("gone", "doc-old", KB, "投资收益的旧版本", 1),       # not in this edition's view
        ("c9", "doc-a", "other-kb", "投资收益另一个库", 1),   # another knowledge base
        ("c8", "doc-a", KB, "投资收益已停用", 0),             # disabled
        ("c1", "doc-a", KB, "合同摘要.txt\n投资收益怎么记？", 1)])  # a generated question for c1
    found = lookup.search("7", "投资收益")
    assert [(f["document"], f["chunk"], f["index"]) for f in found] == [("doc-a", "c1", 0)]
    assert found[0]["name"] == "合同摘要.txt" and found[0]["text"] == DOCS[0]["chunks"][0]["content"]
    assert [f["chunk"] for f in lookup.search("7", "A股")] == ["c3"]
    assert [f["chunk"] for f in lookup.search("7", "report!!!")] == ["c2"]
    assert [f["chunk"] for f in lookup.search("7", "2023")] == ["c2"]  # never an ID column
    assert lookup.search("7", "...") == []
    assert len(lookup.search("7", "收益 A股 report", limit=2)) == 2


def test_each_section_must_match_its_own_index_row(tmp_path, monkeypatch):
    monkeypatch.setitem(globals(), "DOCS", [])
    stale = [("gone", "p1", KB, "SYNLAST " * 8, 1)] * 6
    folder = _edition(tmp_path, monkeypatch, [*stale,
        ("ct1", "p1", KB, "SYNFIRST", 1), ("ct2", "p2", KB, "SYNLAST", 1),
        ("ct2", "p1", KB, "SYNWRONG", 1), ("ct1", "p2", KB, "SYNWRONG", 1),
        ("ct2", "p3", KB, "SYNWRONG", 1), ("ct2", "p2", "another", "SYNWRONG", 1)])
    data = b"SYNFIRST SYNLAST"
    materials.save_original(folder, sha256(data).hexdigest(), data)
    doc = {"id": "p1", "name": "synthetic.txt", "sha256": sha256(data).hexdigest(), "parts": [{"id": "p1"}, {"id": "p2"}], "chunks": [
        {"id": "ct1", "knowledge_id": "p1", "chunk_index": 0, "content": "SYNFIRST"},
        {"id": "ct2", "knowledge_id": "p2", "chunk_index": 0, "content": "SYNLAST"}]}
    library.write(folder / "view.json", {"documents": [doc], "pages": []})
    for term, part, chunk in (("SYNLAST", "p2", "ct2"), ("SYNFIRST", "p1", "ct1")):
        found = lookup.search("7", term, limit=1)
        assert [hit["chunk"] for hit in found] == [chunk]
        assert (found[0]["document"], found[0]["knowledge_id"], found[0]["text"]) == ("p1", part, term)
    assert lookup.search("7", "SYNWRONG") == []
    doc["parts"].pop()
    library.write(folder / "view.json", {"documents": [doc], "pages": []})
    with pytest.raises(lookup.Unavailable):
        lookup.search("7", "SYNLAST")


@pytest.mark.parametrize("target", ["../current.json", "view.json", "binding.json", "data/weknora.db"])
def test_lookup_does_not_follow_another_library_file(tmp_path, monkeypatch, target):
    folder = _edition(tmp_path, monkeypatch)
    original = folder / target
    other = tmp_path / "another"
    original.rename(other)
    original.symlink_to(other)
    with pytest.raises(lookup.Unavailable):
        lookup.search("7", "预付款")


def test_old_single_section_and_invalid_ownership(tmp_path, monkeypatch):
    folder = _edition(tmp_path, monkeypatch)
    view = library.read(folder / "view.json")
    chunk = view["documents"][0]["chunks"][0]
    del chunk["knowledge_id"]
    library.write(folder / "view.json", view)
    assert [hit["chunk"] for hit in lookup.search("7", "预付款")] == ["c1"]
    chunk["knowledge_id"] = "doc-b"
    library.write(folder / "view.json", view)
    with pytest.raises(lookup.Unavailable):
        lookup.search("7", "预付款")


@pytest.mark.parametrize("change", ["head", "sequence", "session", "page_binding"])
def test_search_rechecks_before_returning_a_hit(tmp_path, monkeypatch, change):
    folder = _edition(tmp_path, monkeypatch)
    binding = lookup.bind("7")
    assert lookup.search("7", "预付款", binding=binding)
    snapshot = library.snapshot

    def switch(root, head):
        view = snapshot(root, head)
        if change in ("session", "page_binding"):
            lookup.owners[paths.knowledge_root()].active[change] = "next"
        else:
            current = library.state(root)
            if change == "head":
                current.update(head=None, lineage=[])
            else:
                current["sequence"] += 2
            library.write(folder.parent / "current.json", current)
        return view

    monkeypatch.setattr(library, "snapshot", switch)
    with pytest.raises(lookup.Unavailable):
        lookup.search("7", "预付款", binding=binding)


def test_published_lookup_uses_the_reader_projection_without_releasing_a_draft(tmp_path, monkeypatch):
    from knowledge_fixtures import DRAFT, edition
    folder = _edition(tmp_path, monkeypatch)
    view = edition(folder.parent, "edition-aaaaaaaaaaaa")
    library.activate(folder.parent, library.state(folder.parent), "edition-aaaaaaaaaaaa")
    claim = lookup.wiki_page("7", "claim")
    assert DRAFT not in claim["content"] and "不能确认是否实际到账" in claim["content"]
    assert lookup.wiki_page("7", "[[guide]]")["content"] == view["pages"][0]["content"]


def test_unpublished_pages_and_code_aware_links_never_start_a_helper(tmp_path, monkeypatch):
    folder = _edition(tmp_path, monkeypatch)
    view = library.read(folder / "view.json")
    hidden = {**view["pages"][0], "slug": "hidden", "title": "草稿", "status": "draft"}
    view["pages"].append(hidden)
    view["pages"][0]["content"] = "~~~\n[[investment]]\n~~~"
    library.write(folder / "view.json", view)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("started a helper"))
    assert lookup.wiki_page("7", "hidden") is None
    assert lookup.wiki_page("7", "投资收益")["content"] == "收益页"
    with pytest.raises(lookup.Unavailable):
        lookup.wiki_page("7", "pre-payment")


def test_published_scans_need_the_frozen_transcript(tmp_path, monkeypatch):
    from io import BytesIO
    import pypdfium2
    from app.services.knowledge import local_ocr
    folder = _edition(tmp_path, monkeypatch)
    pdf = pypdfium2.PdfDocument.new()
    pdf.new_page(100, 100).close()
    stream = BytesIO()
    pdf.save(stream)
    pdf.close()
    data = stream.getvalue()
    digest = sha256(data).hexdigest()
    materials.save_original(folder, digest, data)
    view = library.read(folder / "view.json")
    _, carrier, _ = materials.prepare("scan.pdf", data, scans={"1": "合成识别稿"})
    view["documents"][0].update(name="scan.pdf", sha256=digest, engine_sha256=sha256(carrier).hexdigest(),
                                scans={"1": "合成识别稿"})
    library.write(folder / "view.json", view)
    monkeypatch.setattr(local_ocr, "recognize", lambda _: pytest.fail("re-ran OCR"))
    assert "合成识别稿" in lookup.wiki_page("7", "pre-payment")["content"]
    view["documents"][0]["scans"].clear()
    library.write(folder / "view.json", view)
    with pytest.raises(lookup.Unavailable):
        lookup.wiki_page("7", "pre-payment")


def test_lookups_start_no_engine_and_ask_no_model(tmp_path, monkeypatch):
    # The guarantee for the background review: neither lookup can reach a model, because it opens no
    # connection and starts no process.
    _edition(tmp_path, monkeypatch)

    def refuse(*args, **kwargs):
        raise AssertionError("a lookup tried to reach a process or a model")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    assert lookup.search("7", "预付款")
    assert lookup.wiki_page("7", "投资收益")["slug"] == "investment"


def test_search_reads_while_the_engine_holds_the_database(tmp_path, monkeypatch):
    folder = _edition(tmp_path, monkeypatch)
    writer = sqlite3.connect(folder / "data/weknora.db")
    writer.execute("BEGIN IMMEDIATE")
    try:
        assert [f["chunk"] for f in lookup.search("7", "预付款")] == ["c1"]
    finally:
        writer.rollback()
        writer.close()


def test_wiki_page_by_slug_title_or_link(tmp_path, monkeypatch):
    _edition(tmp_path, monkeypatch)
    for ref in ("pre-payment", "预付款返还", "[[预付款返还]]", "[[pre-payment|预付款]]", "pre%2Dpayment"):
        assert lookup.wiki_page("7", ref)["slug"] == "pre-payment"
    assert lookup.wiki_page("7", "[[投资收益#要点]]")["in_links"] == ["pre-payment"]
    assert lookup.wiki_page("7", "不存在") is None


def test_a_case_without_a_knowledge_base(tmp_path, monkeypatch):
    monkeypatch.setattr(app_paths, "DATA_DIR", (tmp_path / "data").resolve())
    assert lookup.search("8", "收益") == [] and lookup.wiki_page("8", "收益") is None
    with pytest.raises(ValueError):
        lookup.search("../7", "收益")
    with pytest.raises(ValueError):
        lookup.search("7", "收益", limit=0)


def _files(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


@pytest.mark.parametrize("engine_running", [False, True])
def test_search_leaves_the_published_edition_untouched(tmp_path, monkeypatch, engine_running):
    folder = _edition(tmp_path, monkeypatch)
    writer = None
    if engine_running:
        # As the engine serving this edition does: an open connection with its WAL files.
        writer = sqlite3.connect(folder / "data/weknora.db")
        writer.execute("SELECT count(*) FROM lite_embeddings").fetchone()
    try:
        before = _files(folder)
        assert lookup.search("7", "预付款") and lookup.wiki_page("7", "投资收益")
        after = _files(folder)
        assert after.keys() == before.keys()
        # The running engine's shared-memory index takes the reader's read mark; every data file is unchanged.
        assert {k: v for k, v in after.items() if not k.endswith("-shm")} == \
               {k: v for k, v in before.items() if not k.endswith("-shm")}
        assert engine_running or not any(k.endswith(("-shm", "-wal")) for k in after)
    finally:
        if writer is not None:
            writer.close()


@pytest.mark.parametrize("damage", ["database", "table", "pointer", "view", "binding"])
def test_a_knowledge_base_that_cannot_be_read_is_unavailable_not_empty(tmp_path, monkeypatch, damage):
    folder = _edition(tmp_path, monkeypatch)
    if damage == "database":
        (folder / "data/weknora.db").write_bytes(b"not a database" * 100)
    elif damage == "table":
        db = sqlite3.connect(folder / "data/weknora.db")
        db.execute("DROP TABLE lite_embeddings_fts")
        db.commit()
        db.close()
    elif damage == "pointer":
        (folder.parent / "current.json").write_text('{"format": 1, "head": "../x", "sequence": 1, "lineage": ["../x"]}')
    elif damage == "view":
        (folder / "view.json").write_text('{"documents": [{"id": "doc-a"}], "pages": []}')
    else:
        (folder / "binding.json").unlink()
    with pytest.raises(lookup.Unavailable):
        lookup.search("7", "预付款")
    if damage in ("pointer", "view"):
        with pytest.raises(lookup.Unavailable):
            lookup.wiki_page("7", "投资收益")


@pytest.mark.parametrize("field", ["documents", "pages", "chunks"])
@pytest.mark.parametrize("tool", ["search", "wiki"])
def test_malformed_collections_are_not_empty_results(tmp_path, monkeypatch, field, tool):
    path = _edition(tmp_path, monkeypatch) / "view.json"
    grant = lookup.bind("7")

    def read():
        if tool == "search":
            return lookup.search("7", "report", binding=grant, for_review=True)
        return lookup.wiki_page("7", "investment", binding=grant)

    assert read()
    view = library.read(path)
    if field == "documents":
        view["pages"] = []  # No dangling reference to cause a separate refusal.
    target = view["documents"][0] if field == "chunks" else view
    target[field] = {}
    library.write(path, view)
    with pytest.raises(lookup.Unavailable):
        read()

    library.write(path, {"documents": [], "pages": []})
    assert read() == ([] if tool == "search" else None)


def test_the_query_is_ported_from_the_shipped_engine():
    # A new engine release can change the index or the query: port it again, then move PORTED_FROM.
    pinned = json.loads((app_paths.ROOT / "scripts/knowledge/upstream.json").read_text(encoding="utf-8"))["weknora"]
    assert (pinned["tag"], pinned["commit"]) == lookup.PORTED_FROM


def test_background_links_use_only_unique_published_slug_aliases(tmp_path, monkeypatch):
    folder = _edition(tmp_path, monkeypatch)
    view = library.read(folder / "view.json")
    source, target = view["pages"]
    source.update(content="见 [[guidex|索引]]。", out_links=["guidex", "hidden", "gone"])
    target.update(slug="GuideX", in_links=["hidden"])
    hidden = {**target, "id": "hidden", "slug": "hidden", "status": "draft"}
    variant = {**target, "id": "other", "slug": "GUIDEX", "status": "draft"}
    view["pages"].extend([hidden, variant])
    library.write(folder / "view.json", view)
    binding = lookup.bind("7")
    linked = lookup.wiki_page("7", "pre-payment", binding=binding)
    assert linked["out_links"] == ["GuideX"]
    assert linked["content"] == "见 [[GuideX|索引]]。"
    for ref in ("GuideX", "[[guidex|索引]]", "gUiDeX"):
        dest = lookup.wiki_page("7", ref, binding=binding)
        assert dest["slug"] == "GuideX" and dest["in_links"] == ["pre-payment"]
    assert lookup.wiki_page("7", "hidden", binding=binding) is None

    variant["status"] = "published"
    library.write(folder / "view.json", view)
    assert lookup.wiki_page("7", "pre-payment")["out_links"] == []
    assert lookup.wiki_page("7", "guidex") is None
    assert lookup.wiki_page("7", "GuideX")["in_links"] == []
    assert lookup.wiki_page("7", "GUIDEX")["slug"] == "GUIDEX"
    target["status"] = variant["status"] = "draft"
    library.write(folder / "view.json", view)
    assert lookup.wiki_page("7", "pre-payment")["out_links"] == []
    assert lookup.wiki_page("7", "guidex") is None
