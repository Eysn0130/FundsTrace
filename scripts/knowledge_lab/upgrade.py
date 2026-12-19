"""Exercise a real upstream SQLite migration on an independent, synthetic v0.9.0 library.

The original DB is never opened by a newer engine. Only a stopped, verified copy migrates.
"""
from contextlib import closing
import json
from pathlib import Path
import secrets
import shutil
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from accept import fingerprint, text
import agent
import evidence
from fixtures import FIRST, SECOND
from gateway import Provider
import library
import runtime as rt
import upstream

OLD, NEW = rt.ROOT / "previous", rt.ROOT


def require(ok, label):
    if not ok:
        raise RuntimeError(label)


def version(folder):
    with closing(sqlite3.connect((folder / "data/weknora.db").as_uri() + "?mode=ro", uri=True)) as db:
        number, dirty = db.execute("select version,dirty from schema_migrations").fetchone()
        require(not dirty, "Dirty database")
        return number


def inspect(root, head, engine, expected):
    view = library.snapshot(root, head)
    docs = view["documents"]
    require(len(docs) == len(expected), "Unexpected document set")
    with library.serve(root, head, engine=engine) as service:
        info = service.api("/system/info")
        pin = upstream.LOCK["previous" if engine == OLD else "weknora"]
        require(info["version"] == pin["tag"] and info["commit_id"] == pin["commit"] and
                info["edition"] == "lite" and not info.get("db_migration_failed"), "Wrong engine")
        require(not library.pending(service), "Pending wiki mutations")
        actual = library.collect(service, docs)
        require(library.integrity(actual) == library.integrity(view), "Wiki content or links changed")
        library.check_citations(actual)
        tools = sorted(t["name"] for t in agent.mcp(service)["tools"])
        require(tools == ["read_document", "search_knowledge", "wiki_read_page", "wiki_search"], "MCP scope")
        for doc, (name, raw) in zip(docs, expected, strict=True):
            require(name == doc["name"] and library.original_copy(service, doc) == raw and
                    library.read_original(service.root, doc) == raw, "Original changed")
            chunks = service.api("/chunks/" + doc["id"] + "?page=1&page_size=100")
            require([(c["id"], c["content"]) for c in chunks] == [(c["id"], c["content"]) for c in doc["chunks"]],
                    "Chunk or chunk ID changed")
            output = agent.mcp(service, "read_document", {"knowledge_id": doc["id"]})
            require(not output.get("isError") and doc["id"] in text(output), "MCP document")
        for mode in ("keyword", "hybrid", "semantic"):
            response = agent.mcp(service, "search_knowledge", {"query": "银行入账回单", "mode": mode, "limit": 3})
            matches = evidence.matched_chunks(docs, [json.dumps(text(response))])
            require(not response.get("isError") and any(d["id"] == docs[0]["id"] for d, c in matches), mode)
        reply = agent.mcp(service, "search_knowledge", {"query": "QH-RX-739", "mode": "keyword"})
        require(not reply.get("isError") and ("YS-4826" in text(reply)) == (len(expected) == 2), "Scope changed")
        pages = agent.mcp(service, "wiki_search", {"query": "退款", "regex": False})
        require(not pages.get("isError") and "退款" in text(pages), "MCP wiki search")
        page = next(p for p in actual["pages"] if p["page_type"] == "concept")
        item = agent.mcp(service, "wiki_read_page", {"slug": page["slug"]})
        require(not item.get("isError") and page["title"] in text(item), "MCP wiki page")
    library.check_database(root / head)
    return {"schema": version(root / head), "version": info["version"], "commit": info["commit_id"],
            "fingerprint": fingerprint(actual), "sources": len(docs), "pages": len(actual["pages"]),
            "nodes": len(actual["graph"]["nodes"]), "edges": len(actual["graph"]["edges"]),
            "originals": True, "chunks": True, "mcp_retrieval": True, "mcp_wiki": True}


def stopped_copy(source, target):
    target.mkdir()
    for name in ("originals", "data"):
        shutil.copytree(source / name, target / name)
    for name in ("binding.json", "view.json"):
        shutil.copyfile(source / name, target / name)


def main():
    rt.check_target()
    start = time.monotonic()
    label = "testupgrade" + secrets.token_hex(3)
    print(label, flush=True)
    root = rt.ROOT / label
    out = rt.ROOT / "logs" / (label + ".json")
    report = {"id": label, "previous": upstream.check_inputs(True), "current": upstream.check_inputs(),
              "old_binary": rt.digest(OLD / rt.WK.name), "new_binary": rt.digest(rt.WK),
              "steps": {}, "complete": False}
    keys = library.seed(root)
    lock = library.own(root)

    def log(name, **facts):
        elapsed = round(time.monotonic() - start, 1)
        report["steps"][name] = {"elapsed": elapsed, **facts}
        rt.write(out, report)
        print(name, elapsed, facts.get("schema"), facts.get("pages"), flush=True)

    def progress(name, **info):
        log(part + "_" + name, **info)

    try:
        log("start")
        with rt.inference(root) as chat, rt.inference(root, rt.EMBED) as emb, \
                Provider(chat, emb, keys["key"], keys["port"]) as p:
            part = "old"
            library.add(root, [FIRST], p, progress, engine=OLD)
            base = library.state(root)
            head = base["head"]
            initial = inspect(root, head, OLD, [FIRST])
            log("previous", **initial)
            source = root / head
            frozen = rt.digest(source / "data/weknora.db")
            candidate = "edition-" + secrets.token_hex(6)
            stopped_copy(source, root / candidate)
            require(rt.digest(root / candidate / "data/weknora.db") == frozen, "Unfaithful database copy")
            converted = inspect(root, candidate, NEW, [FIRST])
            log("migrated", **converted)
            require((initial["schema"], converted["schema"]) == (51, 53) and
                    initial["fingerprint"] == converted["fingerprint"], "Unexpected schema or content")
            library.activate(root, base, candidate)
            part = "new"
            library.add(root, [SECOND], p, progress)
            appended = inspect(root, library.state(root)["head"], NEW, [FIRST, SECOND])
            log("new_write", **appended)
            library.rollback(root, library.state(root))
            restored = inspect(root, candidate, NEW, [FIRST])
            log("new_undo", **restored)
            require(restored == converted, "New library did not roll back")
            require(rt.digest(source / "data/weknora.db") == frozen, "Previous store was modified")
            library.rollback(root, library.state(root), engine=OLD)
            require(library.state(root)["head"] == head, "Old edition not selected")
            back = inspect(root, head, OLD, [FIRST])
            log("old_again", **back)
            require(initial == back, "Fallback mismatch")
            report.update(unchanged_during_upgrade=True, verified_calls=p.summarize())
        report["complete"] = True
        log("done")
    except Exception as exc:
        log("failed", kind=type(exc).__name__)
        raise
    finally:
        lock.close()


if __name__ == "__main__":
    main()
