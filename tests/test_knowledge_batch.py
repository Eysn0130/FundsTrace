"""A batch of files: equal texts are kept apart, and one file that cannot be added does not stop the others.

The engine is a stand-in with a real database file, so that going back to the state before a file is what is tested."""
from contextlib import closing
import hashlib
import json
import sqlite3
from types import SimpleNamespace

import pytest

from knowledge_fixtures import SECOND
from app import paths as app_paths
from app.services.knowledge import engine, evidence, library, paths, service, worker

TEXT = SECOND[1].decode()


class Engine:
    """Refuses a file whose type and bytes it holds from the same source, as WeKnora v0.9.1 does."""
    wiki_off = False

    def __init__(self, root, _engine):
        self.root, self.kb, self.proc = root, "kb", None
        self.path = root / "data/weknora.db"

    def start(self, _keys, *, register=False):
        (self.root / "data/files").mkdir(parents=True, exist_ok=True)
        self.rows("CREATE TABLE IF NOT EXISTS docs(id TEXT, name TEXT, hash TEXT, source TEXT, data BLOB)")
        self.rows("CREATE TABLE IF NOT EXISTS pages(body TEXT)")

    def close(self):
        pass

    def rows(self, sql, *values):
        with closing(sqlite3.connect(self.path)) as db, db:
            return db.execute(sql, values).fetchall()

    def create(self, *_):
        return {"kb": "kb"}

    def keep_waiting(self, _embedding):
        pass

    def upload(self, name, data, source):
        digest = hashlib.sha256(data).hexdigest()
        if self.rows("SELECT 1 FROM docs WHERE hash=? AND source=?", digest, source):
            raise engine.ApiFailure("/knowledge-bases/kb/knowledge/file", 409,
                                    json.dumps({"code": "duplicate_file", "message": "File already exists: " + name}))
        did = f"d{self.rows('SELECT count(*) FROM docs')[0][0]}-{digest[:6]}"
        self.rows("INSERT INTO docs VALUES(?,?,?,?,?)", did, name, digest, source, data)
        (self.root / "data/files" / did).write_bytes(data)
        if not Engine.wiki_off:
            self.rows("INSERT INTO pages VALUES(?)", json.dumps(
                {"id": "p-" + did, "slug": "summary/" + did, "title": name, "content": "", "source_refs": [did + "|" + name],
                 "chunk_refs": [did + "-c"], "version": 1, "status": "published", "page_type": "summary"}))
        return {"id": did}

    def api(self, path, *_args):
        if path.startswith("/chunks/"):
            did = path.split("/")[2].partition("?")[0]
            return [{"id": did + "-c", "knowledge_id": did, "knowledge_base_id": "kb", "chunk_index": 0,
                     "content": self.original(did).decode()}]
        return {"id": "kb"}

    def original(self, did):
        return self.rows("SELECT data FROM docs WHERE id=?", did)[0][0]

    def pages(self):
        return [json.loads(row[0]) for row in self.rows("SELECT body FROM pages")]

    def wiki(self, _tail):
        return {"nodes": [], "edges": []}


@pytest.fixture
def add(tmp_path, monkeypatch):
    monkeypatch.setattr(app_paths, "DATA_DIR", (tmp_path / "data").resolve())
    monkeypatch.setattr(library, "WeKnora", Engine)
    monkeypatch.setattr(library, "pending", lambda _store: {})
    monkeypatch.setattr(library, "set_wiki_mode", lambda _store, on: setattr(Engine, "wiki_off", not on))
    monkeypatch.setattr(engine, "mcp", lambda _store: {"tools": [{"name": name} for name in (
        "read_document", "search_knowledge", "wiki_read_page", "wiki_search")]})
    root = paths.case_root("7")
    library.seed(root)
    provider = SimpleNamespace(calls=[], port=1, key="k", model="m", failures=0, model_failed=False)
    provider.abandon = lambda: provider.__dict__.update(failures=0, model_failed=False)
    waited = []

    def wait(store, did, model, _progress):
        name = store.rows("SELECT name FROM docs WHERE id=?", did)[0][0]
        waited.append(name)
        if "模型" in name:
            model.failures, model.model_failed = 3, True
            raise RuntimeError("Document failed: model")
        if "慢" in name:
            raise TimeoutError("Wiki ingest timeout")
        if "坏" in name:
            raise RuntimeError("Document failed: chunk")
        if "截断" in name:
            model.calls.append({"role": "wiki", "sha256": name, "code": 200, "finish": "length"})
        if "无页" in name:
            store.rows("DELETE FROM pages WHERE body LIKE ?", f'%{did}%')
        if "磁盘" in name:
            raise OSError(28, "No space left on device")
        if "满" in name:
            raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(library, "wait_document", wait)

    def run(*files, index_only=False):
        rejected, events = [], []
        view = library.add(root, [(name, data if isinstance(data, bytes) else data.encode()) for name, data in files],
                           provider, lambda event, **_: events.append(event), engine="/engine", embedding="e",
                           index_only=index_only, rejected=rejected)
        return view, [(name, worker.cause(error)[0]) for name, error in rejected], events
    run.root, run.waited, run.provider = root, waited, provider
    return run


def names(view):
    return [doc["name"] for doc in view["documents"]]


@pytest.mark.parametrize("index_only", [False, True])
def test_files_that_read_the_same_are_kept_apart(add, index_only):
    view, rejected, _ = add(("确认-甲.txt", TEXT), ("无关.txt", "食堂菜单。"), ("确认-乙.txt", TEXT.encode("gb18030")),
                            index_only=index_only)
    assert names(view) == ["确认-甲.txt", "无关.txt", "确认-乙.txt"] and not rejected
    first, _, second = view["documents"]
    assert first["chunks"][0]["content"] == second["chunks"][0]["content"]
    assert first["id"] != second["id"] and first["sha256"] != second["sha256"]
    # Also when the other one is already in the library, with equal parts of one long document as well.
    view, rejected, _ = add(("确认-丙.md", "\ufeff" + TEXT), index_only=index_only)
    assert len({doc["id"] for doc in view["documents"]}) == 4 and not rejected


@pytest.mark.parametrize("bad,code", [("坏.txt", "not_indexed"), ("截断.txt", "model_budget"), ("无页.txt", "missing_wiki")])
@pytest.mark.parametrize("place", [0, 1, 2])
def test_a_file_that_cannot_be_added_leaves_no_trace(add, bad, code, place):
    before, _, _ = add(("已有.txt", "已有资料。"))
    files = [("一.txt", "第一份。"), ("二.txt", "第二份。")]
    files.insert(place, (bad, "不能收入的内容。"))
    view, rejected, events = add(*files)
    assert names(view) == ["已有.txt", "一.txt", "二.txt"] and rejected == [(bad, code)]
    assert view["documents"][0] == before["documents"][0]
    assert events.count("chunks") == 2 and events.count("skipped") == 1
    folder = add.root / library.state(add.root)["head"]
    with closing(sqlite3.connect(folder / "data/weknora.db")) as db:
        assert db.execute("SELECT count(*) FROM docs").fetchone() == (3,)
    assert len(view["pages"]) == 3 and len(list((folder / "data/files").iterdir())) == 3
    assert not (folder / library.CHECKPOINT).exists() and len(list((folder / "originals").iterdir())) == 3


def test_nothing_is_published_when_no_file_is_left_or_the_cause_is_not_a_file(add):
    add(("已有.txt", "已有资料。"))
    before = library.state(add.root)
    for files in ([("坏一.txt", "甲。"), ("坏二.txt", "乙。")], [("一.txt", "甲。"), ("磁盘.txt", "乙。")],
                  [("一.txt", "甲。"), ("满.txt", "乙。")], [("坏.txt", "丙。")]):
        with pytest.raises((RuntimeError, OSError, sqlite3.Error)) as failed:
            add(*files)
        assert worker.cause(failed.value)[0] == ("not_indexed" if "坏" in files[-1][0] else "capacity")
        assert library.state(add.root) == before


def test_a_file_that_cannot_be_read_does_not_stop_the_others(add):
    view, rejected, _ = add(("破损.docx", b"PK broken"), ("一.txt", "甲。"))
    assert names(view) == ["一.txt"] and rejected == [("破损.docx", "unreadable")]


def test_room_for_the_copy_is_asked_for_before_a_batch_starts(add, monkeypatch):
    view, _, _ = add(("已有.txt", "已有资料。"))
    head = library.state(add.root)["head"]
    single = library.require_capacity(add.root, head, 10)
    size = (add.root / head / "data/weknora.db").stat().st_size
    assert library.require_capacity(add.root, head, 10, copies=2) == single + 40 + size
    # The copy of the file before is gone when the next one is made, so one copy is all a batch needs.
    seen, usage = [], library.shutil.disk_usage
    monkeypatch.setattr(library.shutil, "disk_usage",
                        lambda path: seen.append((path / library.CHECKPOINT).exists()) or usage(path))
    add(("一.txt", "甲。"), ("二.txt", "乙。"))
    assert len(seen) > 2 and not any(seen)
    monkeypatch.setattr(library.shutil, "disk_usage", lambda _path: SimpleNamespace(free=single + size // 2))
    with pytest.raises(ValueError, match="Insufficient space"):
        add(("三.txt", "丙。"), ("四.txt", "丁。"))


@pytest.mark.parametrize("kind,code", [("模型", "model_failed"), ("慢", "timeout")])
def test_a_failing_model_is_started_for_two_files_at_most(add, kind, code):
    view, rejected, _ = add(("一.txt", "甲。"), (kind + "一.txt", "乙。"), (kind + "二.txt", "丙。"), ("三.txt", "丁。"))
    assert names(view) == ["一.txt"] and [found for _, found in rejected] == [code, code, "not_tried"]
    assert not any(name.startswith("三") for name in add.waited) and not add.provider.model_failed
    # One file on which the model fails, then one it can read.
    view, rejected, _ = add((kind + ".txt", "戊。"), ("四.txt", "己。"))
    assert names(view) == ["一.txt", "四.txt"] and rejected == [(kind + ".txt", code)]


def ask(view, folder, chunk, question, answer):
    proof = [json.dumps(f'<chunk chunk_id="{chunk["id"]}" chunk_index="0" knowledge_id="{chunk["knowledge_id"]}">'
                        f'<content>{chunk["content"]}</content></chunk>', ensure_ascii=False)]
    why = {}
    text, ids, blocked = evidence.verified_answer(folder, view["documents"], proof, question, answer, diagnostics=why)
    print(why)
    _, cited = evidence.reference_links(view["documents"], {"text": text, "ids": ids, "blocked": blocked})
    return blocked, [view["documents"][i]["name"] for i in range(len(view["documents"]))
                     if view["documents"][i]["id"] in ids], [row["name"] for row in cited]


def test_an_answer_lists_every_document_that_holds_its_text(add):
    view, _, _ = add(("确认-甲.txt", TEXT), ("无关.txt", "食堂菜单。"), ("确认-乙.txt", TEXT.encode("gb18030")))
    folder = add.root / library.state(add.root)["head"]
    found = view["documents"][0]["chunks"][0]
    both = ["确认-甲.txt", "确认-乙.txt"]
    asked, said = "登记编号 QH-RX-739 的登记金额是多少？", "登记编号 QH-RX-739，本次退款申请登记的金额为人民币 8600.00 元。"
    for question, answer in ((asked, said + "（确认-甲.txt）"), ("确认-乙.txt 里" + asked, said + "（确认-乙.txt）"),
                             (asked, said + "（确认-甲.txt、确认-乙.txt）")):
        assert ask(view, folder, found, question, answer) == (False, both, both)
    # The other one cannot be opened: the answer stands on the one that was read.
    second = folder / "originals" / view["documents"][2]["sha256"]
    second.chmod(0o600)
    second.write_bytes(b"damaged")
    assert ask(view, folder, found, asked, said + "（确认-甲.txt）") == (False, both[:1], both[:1])


@pytest.mark.parametrize("later", ["另一份登记编号 QH-RX-740，金额为人民币 9900.00 元。", "本登记作废。"])
def test_a_shared_passage_does_not_make_another_document_a_source(add, later):
    """The other document goes on after the passage: with other facts, or taking it back. Nobody has read that."""
    view, _, _ = add(("确认-甲.txt", TEXT), ("确认-乙.txt", TEXT + "\n" + later))
    folder = add.root / library.state(add.root)["head"]
    first, second = view["documents"]
    shared = first["chunks"][0]
    second["chunks"] = [{**second["chunks"][0], "content": shared["content"]},
                        {**second["chunks"][0], "id": "later", "chunk_index": 1, "content": later}]
    asked, said = "登记编号 QH-RX-739 的登记金额是多少？", "登记编号 QH-RX-739，本次退款申请登记的金额为人民币 8600.00 元。"
    assert ask(view, folder, shared, asked, said + "（确认-甲.txt）") == (False, ["确认-甲.txt"], ["确认-甲.txt"])
    assert ask(view, folder, shared, "确认-乙.txt 里" + asked, said + "（确认-乙.txt）")[0]


def test_the_page_gets_names_and_the_journal_only_codes():
    refused = engine.ApiFailure("/knowledge-bases/kb/knowledge/file", 409,
                                json.dumps({"code": "duplicate_file", "message": "File already exists: 秘密.txt"}).encode())
    rows = worker.left_out([("秘密.txt", refused), ("另一.txt", RuntimeError("Wiki ingest timeout"))])
    recorded, work = [], {"total": 3}
    service.KnowledgeService.left_out(SimpleNamespace(record=lambda event, **info: recorded.append((event, info))),
                                      work, {"rejected": rows})
    assert work["rejected"] == [{"name": "秘密.txt", "reason": "engine"}, {"name": "另一.txt", "reason": "timeout"}]
    assert recorded == [("files_left_out", {"total": 3, "files": [
        {"code": "engine", "kind": "ApiFailure", "answer": {"http": 409, "code": "duplicate_file"}},
        {"code": "timeout", "kind": "RuntimeError", "answer": None}]})]


@pytest.mark.parametrize("body,code", [(b'{"error":{"code":1007,"message":"x"}}', "1007"), (b"<html>", None),
                                       (b'{"code":"\xe7\xa7\x98 a"}', None), (b"[]", None), (b"", None)])
def test_only_a_plain_code_is_taken_from_the_engines_answer(body, code):
    assert engine.ApiFailure("/x", 500, body).answer == {"http": 500, "code": code}
