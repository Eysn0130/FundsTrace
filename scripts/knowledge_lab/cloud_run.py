"""One explicitly requested API experiment on new synthetic material only."""
from scoring import score
import secrets
import time

from runtime import ROOT, EMBED, inference, write, read
from gateway import Provider
import agent
import library
from fixtures import FIRST, SECOND, QUESTION
from accept import fingerprint, text


def retry_grounded(store, provider):
    """One bounded follow-up on the same verified filing after an answer has been withheld."""
    return agent.ask(store, provider, QUESTION, concise=True)


def run(remote):
    # A new paid acceptance only runs on the embedded fixtures. Never take
    # a workspace or old decision from the command line.
    root = ROOT / ("testcloud" + secrets.token_hex(3))
    keys = library.seed(root)
    owner = library.own(root)
    output = root.name
    report = {"run": root.name, "model": remote.name, "scope": "two-synthetic-documents", "steps": {}, "tests": {}}
    start = time.monotonic()
    provider = None

    def save(name, **metrics):
        elapsed = round(time.monotonic() - start, 2)
        report["seconds"] = elapsed
        report["requests"] = remote.calls
        report["tokens"] = remote.consumed
        report["steps"][name] = {"time": elapsed, **metrics}
        if provider:
            report["calls"] = list(provider.calls)
        write(ROOT / "logs" / (output + ".json"), report)
        print(name, elapsed, remote.calls, remote.consumed, flush=True)

    def check(name, value):
        report["tests"][name] = bool(value)
        print(name, bool(value), flush=True)

    def query(before, label, positive):
        with library.serve(root, before["head"]) as store:
            docs = library.snapshot(root, before["head"])["documents"]
            if [library.original_copy(store, d) for d in docs] != [v for _, v in ([FIRST, SECOND] if positive else [FIRST])]:
                raise RuntimeError("Unexpected input")
            actual = library.collect(store, docs)
            snap = fingerprint(actual)
            check(label+"_cold", snap == fingerprint(library.snapshot(root, before["head"])))
            if not report["tests"][label+"_cold"]:
                raise ValueError("Frozen Wiki changed")
            check(label+"_graph", bool(actual["graph"]["edges"]))
            check(label+"_origins", all(r.split("|")[0] in {d["id"] for d in docs}
                                        for p in actual["pages"] for r in p.get("source_refs") or []))
            mcp = agent.mcp(store, "search_knowledge", {"mode": "keyword", "query": "QH-RX-739"})
            check(label+"_scope", not mcp.get("isError") and ("YS-4826" in text(mcp)) == positive)
            answer, stats = agent.ask(store, provider, QUESTION)
            if positive and stats["source_guard"] and docs[1]["id"] in provider.verified_ids:
                save(label + "_withheld", tools=stats)
                answer, stats = retry_grounded(store, provider)
            evidence = "".join(provider.tool_evidence)
            facts = score(answer)
            check(label+"_evidence", ("YS-4826" in evidence and "8600" in evidence) if positive
                  else "YS-4826" not in evidence and "8600" not in evidence)
            check(label+"_answer", (all(facts.values()) and not stats["source_guard"]
                                     and docs[1]["id"] in provider.verified_ids) if positive
                  else (not facts["code_found"] and not facts["amount_found"] and facts["uncertain"]
                        and facts["no_settlement_claim"] and stats["source_guard"]))
            save(label, fingerprint=snap, pages=len(actual["pages"]), nodes=len(actual["graph"]["nodes"]),
                 edges=len(actual["graph"]["edges"]), source_count=len(docs), tools=stats, facts=facts)
            return snap

    try:
        save("begin")
        agent.check_runtime()
        with inference(root, EMBED) as emb, Provider(remote, emb, keys["key"], keys["port"], remote.name) as provider:
            def stage(event, **fields):
                save(f"{part}_{event}", **fields)
            part = "A"
            library.add(root, [FIRST], provider, stage)
            first = query(library.state(root), "before", False)
            part = "B"
            library.add(root, [SECOND], provider, stage)
            query(library.state(root), "added", True)
            library.rollback(root, library.state(root))
            last = query(library.state(root), "restored", False)
            check("rollback_identity", first == last)
            check("all_call_statuses", all(c.get("code") == 200 and c.get("finish") != "length" for c in provider.calls))
            passed = all(report["tests"].values())
            save("done", passed=passed)
            if not passed:
                raise RuntimeError("Cloud trial incomplete")
    except Exception as exc:
        save("failed", reason=type(exc).__name__)
        raise
