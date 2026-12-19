"""Independent Windows assertions. A second boot must re-read the service, not only the UI projection."""
import hashlib
import json
from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent
from scoring import score
from fixtures import FIRST, SECOND, QUESTION
from gateway import Provider
import library
import runtime as rt


def text(result):
    return "\n".join(item["text"] for item in result.get("content", []) if item.get("type") == "text")


def fingerprint(view):
    def pages():
        for row in view["pages"]:
            yield {k: row.get(k) for k in ("slug", "title", "content", "version", "page_type",
                                           "source_refs", "chunk_refs", "in_links", "out_links")}
    graph = view["graph"]
    values = {"pages": sorted(pages(), key=lambda x: x["slug"]), "docs": view["documents"],
              "edges": sorted([e["source"], e["target"]] for e in graph.get("edges") or []),
              "nodes": sorted(n["slug"] for n in graph.get("nodes") or [])}
    return hashlib.sha256(json.dumps(values, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def main(root, label, second, *, question=True, model=None):
    owner = library.own(root)
    start = time.monotonic()
    report = {"id": label, "results": {}, "metrics": {}}
    base = library.state(root)
    head = base["head"]
    view = library.snapshot(root, head)
    report["base"] = base

    def record(name, value, *, metric=False):
        report["metrics" if metric else "results"][name] = value
        report["elapsed"] = round(time.monotonic() - start, 1)
        rt.write(root / (label + ".json"), report)
        print(name, len(value) if name == "dsh_calls" else value, flush=True)

    record("snapshot", fingerprint(view), metric=True)
    expected_docs = [FIRST, SECOND] if second else [FIRST]
    record("source_hashes", [i["sha256"] for i in view["documents"]] ==
           [hashlib.sha256(v).hexdigest() for n, v in expected_docs])
    pages = view["pages"]
    record("page_count", len(pages), metric=True)
    record("node_count", len(view["graph"]["nodes"]), metric=True)
    record("edge_count", len(view["graph"]["edges"]), metric=True)
    record("chunk_refs", sum(len(p.get("chunk_refs") or []) for p in pages), metric=True)
    record("page_types", [p["page_type"] for p in pages], metric=True)
    record("linked_graph", len(view["graph"]["nodes"]) > 1 and bool(view["graph"]["edges"]))
    record("wiki_scope", ("YS-4826" in str(view)) == second)
    record("automatic_links", any("[[" in p["content"] for p in pages))
    record("no_orphan_graph_pages", all(n["slug"] in {p["slug"] for p in pages} for n in view["graph"]["nodes"]))
    keys = rt.read(root / "private.json")
    agent.check_runtime()
    record("dsh_verified", True)
    record("model", model["id"] if model else rt.ALIAS, metric=True)
    with rt.inference(root, model) as chat, rt.inference(root, rt.EMBED) as emb, \
            Provider(chat, emb, keys["key"], keys["port"], model["id"] if model else rt.ALIAS) as provider, library.serve(root, head) as store:
        bound = agent.endpoint(store)
        record("cold_start", store.api("/knowledge-bases/" + store.kb)["id"] == store.kb)
        actual = library.collect(store, view["documents"])
        record("cold_fingerprint", fingerprint(actual), metric=True)
        record("cold_wiki_and_graph", fingerprint(actual) == fingerprint(view))
        tools = sorted(t["name"] for t in agent.mcp(store)["tools"])
        record("mcp_tools", tools, metric=True)
        record("limited_tools", tools == ["read_document", "search_knowledge", "wiki_read_page", "wiki_search"])
        for index, doc in enumerate(view["documents"]):
            downloaded = library.original_copy(store, doc)
            m = agent.mcp(store, "read_document", {"knowledge_id": doc["id"]})
            tag = "QH-RX-739" if index else "QH-GD-11"
            record("original_%s" % index, downloaded == expected_docs[index][1])
            record("mcp_document_%s" % index, not m.get("isError") and tag in text(m))
            chunks = store.api("/chunks/" + doc["id"] + "?page_size=100")
            record("cold_chunks_%s" % index, [(c["id"], c["content"]) for c in chunks] ==
                   [(c["id"], c["content"]) for c in doc["chunks"]])
        candidate = next((p for p in pages if p["page_type"] not in ("index", "overview")), pages[0])
        page = agent.mcp(store, "wiki_read_page", {"slug": candidate["slug"]})
        record("mcp_page", not page.get("isError") and candidate["title"] in text(page))
        for mode in ("keyword", "hybrid", "semantic"):
            sr = agent.mcp(store, "search_knowledge", {"query": "银行入账回单", "mode": mode, "limit": 3})
            record(mode, not sr.get("isError") and "QH-GD-11" in text(sr))
        wiki = agent.mcp(store, "wiki_search", {"query": "退款", "regex": False})
        record("mcp_wiki_search", not wiki.get("isError") and "退款" in text(wiki))
        alone = agent.mcp(store, "search_knowledge", {"query": "QH-RX-739", "mode": "keyword"})
        record("retrieval_scope", not alone.get("isError") and (("YS-4826" in text(alone)) == second))
        # Nonexistent scope must be rejected, even if the default scope holds the search term.
        denied = agent.mcp(store, "wiki_search", {"query": "退款", "knowledge_base_ids": ["absent-scope"]})
        record("reject_other_scope", bool(denied.get("isError")))
        if question:
            pos = len(provider.calls)
            try:
                answer, trace = agent.ask(store, provider, QUESTION)
                record("dsh", trace, metric=True)
                evidence = "\n".join(provider.tool_evidence)
                record("direct_evidence", {"guideline": "QH-GD-11" in evidence,
                                           "registration": "QH-RX-739" in evidence,
                                           "supplement": "YS-4826" in evidence}, metric=True)
                record("tool_grounding", ("YS-4826" in evidence and "8600" in evidence) if second
                       else ("YS-4826" not in evidence and "8600" not in evidence))
                record("read_from_tools", trace["tool_replies"] > 0 and bool(trace["tool_names"]))
                facts = score(answer)
                record("answer_facts", facts, metric=True)
                record("answer", (all(facts.values()) and not trace["source_guard"]
                                  and view["documents"][1]["id"] in provider.verified_ids) if second
                       else (not facts["code_found"] and not facts["amount_found"] and facts["uncertain"]
                             and facts["no_settlement_claim"] and trace["source_guard"]))
            except Exception as exc:
                record("dsh_error", type(exc).__name__, metric=True)
                record("answer", False)
                raise
            finally:
                record("dsh_calls", provider.calls[pos:], metric=True)
        record("provider", provider.summarize(), metric=True)
    if not all(v is True for v in report["results"].values()):
        raise RuntimeError("One or more checks failed")
    record("complete", True)


if __name__ == "__main__":
    rt.check_target()
    if not re.fullmatch(r"test\w+", sys.argv[1]) or not re.fullmatch(r"[a-z0-9-]+", sys.argv[2]):
        raise ValueError("Use a named test and a new report label")
    target = rt.ROOT / sys.argv[1]
    if (target / (sys.argv[2] + ".json")).exists():
        raise FileExistsError("Keep the first receipt")
    main(target, sys.argv[2], "second" in sys.argv, question="skip" not in sys.argv, model=rt.NINE if "9b" in sys.argv else None)
