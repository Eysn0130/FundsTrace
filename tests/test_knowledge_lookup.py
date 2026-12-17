"""The background review's read-only lookups in a case's knowledge base: keyword search and wiki pages.

A synthetic edition with the engine's table shapes (WeKnora Lite v0.9.1 sqlite retriever); no engine, no model.
"""
import json
import socket
import sqlite3
import subprocess

import pytest

from app import paths as app_paths
from app.services.knowledge import library, lookup, paths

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
    head = "edition-0123456789ab"
    folder = root / head
    (folder / "data").mkdir(parents=True)
    library.write(root / "current.json", {"format": paths.FORMAT, "head": head, "sequence": 1, "lineage": [head]})
    library.write(folder / "binding.json", {"kb": KB, "mcp": "/mcp/x"})
    library.write(folder / "view.json", {"documents": DOCS, "pages": PAGES, "graph": {"nodes": [], "edges": []}})
    db = sqlite3.connect(folder / "data/weknora.db")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE lite_embeddings (id INTEGER PRIMARY KEY, source_id TEXT, source_type INTEGER, "
               "chunk_id TEXT, knowledge_id TEXT, knowledge_base_id TEXT, tag_id TEXT, content TEXT, is_enabled INTEGER)")
    # The engine's own statement (repository.go initFTS5).
    db.execute("""CREATE VIRTUAL TABLE lite_embeddings_fts USING fts5(
        content, source_id, chunk_id, knowledge_id, knowledge_base_id,
        content='', contentless_delete=1, tokenize='unicode61')""")
    rows = [(c["id"], d["id"], KB, c["content"], 1) for d in DOCS for c in d["chunks"]] + list(extra_rows)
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
        ("c8", "doc-a", KB, "投资收益已停用", 0)])            # disabled
    found = lookup.search("7", "投资收益")
    assert [(f["document"], f["chunk"], f["index"]) for f in found] == [("doc-a", "c1", 0)]
    assert found[0]["name"] == "合同摘要.txt" and found[0]["text"] == DOCS[0]["chunks"][0]["content"]
    assert [f["chunk"] for f in lookup.search("7", "A股")] == ["c3"]
    assert [f["chunk"] for f in lookup.search("7", "report!!!")] == ["c2"]
    assert [f["chunk"] for f in lookup.search("7", "2023")] == ["c2"]  # never an ID column
    assert lookup.search("7", "...") == []
    assert len(lookup.search("7", "收益 A股 report", limit=2)) == 2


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
