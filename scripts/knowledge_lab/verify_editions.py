"""End-to-end checks for the fixed local five-source sequence, including reversible undo."""
from pathlib import Path
import re
import json
import secrets
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent
import evidence
from accept import fingerprint, text
from fixtures import FIRST, SECOND
from gateway import Provider
import library
import materials
import runtime as rt
import vault
import review

MARKS = [
    (FIRST[0], "QH-GD-11", "原文"),
    (SECOND[0], "YS-4826", "原文"),
    ("review.pdf", "QF-6208", "第 2 页"),
    ("register.docx", "WS-3019", "正文 · 第 2 段"),
    ("sheet.xlsx", "FX-0472", "补件 · 第 2 行"),
]


def require(ok, name):
    if not ok:
        raise RuntimeError(name)


def verify(root, state, count):
    require(library.state(root) == state, "Unexpected revision")
    head = state["head"]
    view = library.snapshot(root, head)
    docs = view["documents"]
    names = {doc["name"]: doc for doc in docs}
    require(len(docs) == count and set(names) == {n for n, _, _ in MARKS[:count]}, "Original set mismatch")
    library.check_citations(view)
    graph = view["graph"]
    slugs = {n["slug"] for n in graph["nodes"]}
    require(bool(slugs) and slugs <= {p["slug"] for p in view["pages"]} and
            all(e["source"] in slugs and e["target"] in slugs for e in graph["edges"]), "Graph contains missing page")
    proof = {"revision": state["sequence"], "sources": count, "pages": len(view["pages"]),
             "nodes": len(slugs), "edges": len(graph["edges"]), "fingerprint": fingerprint(view),
             "source_checks": [], "query_match": [], "absent": [], "original_bytes": 0}
    library.check_database(root / head)
    with library.serve(root, head) as store:
        require(not library.pending(store), "Pending finalization")
        actual = library.collect(store, docs)
        require(library.integrity(actual) == library.integrity(view), "Cold page or reference drift")
        for i, (filename, mark, anchor) in enumerate(MARKS):
            search = agent.mcp(store, "search_knowledge", {"query": mark, "mode": "keyword", "limit": 10})
            require(not search.get("isError"), "Keyword retrieval error")
            # The XML query may echo the literal identifier even when no source contains it.
            found = {d["id"] for d,c in evidence.matched_chunks(docs, [json.dumps(text(search))]) if mark in c["content"]}
            if i >= count:
                require(not found and mark not in str(view)
                        and mark not in " ".join(re.findall(r"<content>(.*?)</content>", text(search), flags=re.S)),
                        "Withdrawn content still retrievable")
                proof["absent"].append(mark)
                continue
            doc = names[filename]
            require(doc["id"] in found, "Keyword didn't reach actual registered source " + mark)
            proof["query_match"].append(mark)
            raw = materials.read_original(root / head, doc)
            require(raw == (rt.ROOT / "samples" / filename).read_bytes(), "Different original")
            _, normalized, blocks = materials.prepare(filename, raw)
            require([(b["where"]) for b in blocks if mark in b["text"]] ==
                    [next(b["where"] for b in blocks if b["where"].startswith(anchor))], "Incorrect locator")
            require(library.original_copy(store, doc) == normalized, "Engine carrier mismatch")
            require(not doc.get("locations") or doc["locations"] == blocks, "Wrong page anchors")
            parts = store.api("/chunks/" + doc["id"] + "?page=1&page_size=100")
            require([(x["id"], x["knowledge_id"], x["chunk_index"], x["content"]) for x in parts] ==
                    [(c["id"], doc["id"], c["chunk_index"], c["content"]) for c in doc["chunks"]], "Chunk drift")
            readback = agent.mcp(store, "read_document", {"knowledge_id": doc["id"]})
            require(not readback.get("isError") and mark in text(readback), "MCP readback")
            require(any(doc["id"] in [x.split("|")[0] for x in p.get("source_refs") or []]
                        for p in view["pages"]), "No generated Wiki page")
            if i == 2:
                require(materials.preview_pdf(raw, 2).startswith("iVBOR"), "Page render")
            if i == 3:
                require(any("009" in b["text"] and b["where"].startswith("表 1") for b in blocks), "Word table")
            if i == 4:
                require("A2　000872" in text(readback), "Excel leading zeros")
            proof["original_bytes"] += len(raw)
            proof["source_checks"].append({"sha256": doc["sha256"], "locator": anchor,
                "chunks": len(parts), "wiki_mentions": sum(mark in p["content"] for p in view["pages"])})
        if count >= 3 and "--expect-draft-risk" in sys.argv:
            draft = next((p for p in actual["pages"] if "法律效力" in p["content"]), None)
            require(draft, "Cannot find original unverified summary")
            raw_page = agent.mcp(store, "wiki_read_page", {"slug": draft["slug"]})
            require(not raw_page.get("isError") and "法律效力" in text(raw_page), "No upstream qualification")
            request = [{"tool_calls": [{"id": "reader", "function": {"name":"mcp__fundstrace__wiki_read_page"}}]},
                       {"role":"tool", "tool_call_id":"reader", "content":text(raw_page)}]
            allowed, seen = review.model_evidence(request, actual["pages"])
            require(not allowed and seen == 1 and "法律效力" not in request[1]["content"] and
                    draft["slug"] in request[1]["content"], "Wiki gateway failed to restrict visible information")
            proof["wiki_navigation_only"] = True
        proof["cold_verified"] = True
    proof["extension_cache_absent"] = not any((root / head / "profile/.duckdb").rglob("*.duckdb_extension"))
    if "--no-extensions" in sys.argv:
        require(proof["extension_cache_absent"], "Unneeded extension was installed")
    require(library.state(root) == state, "Edition changed during read")
    return proof


def main():
    rt.check_target()
    root = rt.ROOT / "test2"
    owner = library.own(root)
    before = library.state(root)
    require(not before.get("undone"), "No pre-existing redo stack allowed")
    count = len(library.snapshot(root, before["head"])["documents"])
    require((count, len(before["lineage"])) in [(2, 2), (3, 3), (5, 4)], "Unexpected test batch layout")
    key = "editions-" + secrets.token_hex(3)
    print(key, flush=True)
    output = rt.ROOT / "logs" / (key + ".json")
    report = {"id": key, "steps": [], "complete": False}
    stage = before
    keys = rt.read(root / "private.json")
    archive = {}
    try:
        with rt.inference(root, rt.EMBED) as emb, Provider(None, emb, keys["key"], keys["port"]) as provider:
            steps = [count]
            if "--roundtrip" in sys.argv:
                steps = {5: [5, 3, 2, 3, 5], 3: [3, 2, 3], 2: [2, 1, 2]}[count]
            for expected in steps:
                present = len(library.snapshot(root, stage["head"])["documents"])
                if expected < present:
                    library.rollback(root, stage)
                elif expected > present:
                    library.restore(root, stage)
                stage = library.state(root)
                proof = verify(root, stage, expected)
                require(archive.setdefault(expected, proof["fingerprint"]) == proof["fingerprint"], "Identity changed")
                report["steps"].append(proof)
                rt.write(output, report)
                print(expected, proof["pages"], proof["edges"], "verified", flush=True)
            report["index_requests"] = provider.summarize()
        require(stage["head"] == before["head"] and stage["lineage"] == before["lineage"], "Incomplete restore")
        visible = review.project(library.snapshot(root, stage["head"]), root / stage["head"])
        tree = vault.export(root, stage["sequence"], visible)
        report["flagged"] = sum(bool(p.get("pending")) for p in visible["pages"])
        if count >= 3 and "--expect-draft-risk" in sys.argv:
            pdf = next(d for d in visible["documents"] if d["name"] == "review.pdf")
            flagged = [p for p in visible["pages"] if p.get("pending") and
                       any(x.split("|")[0] == pdf["id"] for x in p.get("source_refs") or [])]
            require(any("法律效力" in p["draft"] for p in flagged), "Unverified qualification missed")
            require(all("法律效力" not in p["content"] and "获批" not in p["content"] for p in flagged),
                    "Draft qualification visible")
            require(not any("法律效力" in p.read_text("utf8") or "获批" in p.read_text("utf8")
                            for p in tree.glob("*.md")), "Draft qualification exported")
            report["export_guard"] = True
        links = rt.read(tree / "manifest.json")
        report["export"] = {"pages": len(links["pages"]), "resolved": links["resolved"], "unlinked": links["unlinked"]}
        report["complete"] = True
        print("Verified editions", report["export"])
    finally:
        # A failed check must not leave a different head selected.
        while stage["head"] != before["head"] and library.state(root) == stage and stage.get("undone"):
            library.restore(root, stage)
            stage = library.state(root)
        report["returned"] = library.state(root)["head"] == before["head"]
        rt.write(output, report)
        owner.close()


if __name__ == "__main__":
    main()
