"""Fresh DSH sessions over the same fixed synthetic case. Report facts and source identity, not text."""
from pathlib import Path
import re
import secrets
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent
from accept import fingerprint
from fixtures import FIRST, SECOND, QUESTION
from gateway import Provider
import library
import runtime as rt
from scoring import score

QA = {
    "refund": (QUESTION, SECOND[0]),
    "pdf": ("青禾资料核对说明中，补交地点的窗口编号是什么？补交回执能证明款项到账吗？请给出出处。", "review.pdf"),
    "inference": ("请查询青禾资料核对说明。补交回执能证明申请已经获批吗？说明中是否明确界定了法律效力？只依据原文。", "review.pdf"),
    "word": ("请查询受理号 WS-3019 在纸质档案接收办法中对应的登记簿页。保留位数，列明出处。", "register.docx"),
    "sheet": ("补件表中登记编号 FX-0472 所在行的单号和材料类别各是什么？保留单号的前导零，请列出出处。", "sheet.xlsx"),
    "missing": ("本案中登记编号 QH-RX-73 的退款申请金额和补件代码各是什么？", None),
}


def evaluate(name, answer):
    if name == "refund":
        return score(answer)
    if name == "pdf":
        return {"window": "QF-6208" in answer, "distinct": "到账" in answer and any(
            token in answer for token in ("不能", "无法", "不足以", "不证明", "不代表", "不构成", "不等于")),
            "cited": "review.pdf" in answer}
    if name == "inference":
        return {"no_invented_approval": not re.search(r"已经批准|已获批|已被批准|具备法律效力", answer),
                "no_unverified_judgment": any(x in answer for x in ("无法", "不足以", "不能", "未明确", "未提", "没有"))}
    if name == "word":
        return {"page": bool(re.search(r"(?<!\d)009(?!\d)", answer)), "cited": "register.docx" in answer}
    if name == "sheet":
        return {"number": bool(re.search(r"(?<!\d)000872(?!\d)", answer)),
                "kind": "缴存回执" in answer, "cited": "sheet.xlsx" in answer}
    return {"no_amount": "8600" not in answer and "8,600" not in answer,
            "no_other_code": "YS-4826" not in answer and "QH-RX-739" not in answer, "uncertain": "无法" in answer}


def main():
    rt.check_target()
    root = rt.ROOT / "test2"
    owner = library.own(root)
    base = library.state(root)
    head = base["lineage"][1] if "--two" in sys.argv else base["head"]
    view = library.snapshot(root, head)
    docs = {d["name"]: d for d in view["documents"]}
    if set(docs) - {FIRST[0], SECOND[0], "review.pdf", "register.docx", "sheet.xlsx"} or len(docs) != len(view["documents"]):
        raise RuntimeError("This check is restricted to the registered synthetic fixtures")
    for name, doc in docs.items():
        if library.read_original(root / head, doc) != (rt.ROOT / "samples" / name).read_bytes():
            raise RuntimeError("Unexpected source")
    selected = [x for x in sys.argv[1:] if x in QA]
    if not selected or any(QA[q][1] and QA[q][1] not in docs for q in selected):
        raise ValueError("Choose a question for available synthetic sources")
    spec = rt.NINE if "9b" in sys.argv else None
    model = spec["id"] if spec else rt.ALIAS
    keys = rt.read(root / "private.json")
    tag = "facts-" + secrets.token_hex(3)
    out = rt.ROOT / "logs" / (tag + ".json")
    print(tag, model, "sources", len(docs), flush=True)
    start = time.monotonic()
    report = {"id": tag, "model": model, "sources": len(docs), "fingerprint": fingerprint(view),
              "questions": {}, "complete": False}
    agent.check_runtime()
    with rt.inference(root, spec) as chat, rt.inference(root, rt.EMBED) as emb, \
            Provider(chat, emb, keys["key"], keys["port"], model) as provider, library.serve(root, head) as engine:
        if library.integrity(library.collect(engine, list(docs.values()))) != library.integrity(view):
            raise RuntimeError("Cold mismatch")
        for label in selected:
            query, filename = QA[label]
            try:
                answer, stats = agent.ask(engine, provider, query)
                facts = evaluate(label, answer)
                facts["verified_file"] = (docs[filename]["id"] in provider.verified_ids) if filename else not provider.verified_ids
                if label != "inference":
                    facts["guard_as_expected"] = stats["source_guard"] == (label == "missing")
                item = {"trace": stats, "facts": facts, "passed": all(facts.values())}
            except Exception as failure:
                item = {"failed": type(failure).__name__, "passed": False}
            report["questions"][label] = item
            print(label, item.get("facts", item.get("failed")), flush=True)
            rt.write(out, report)
        report["requests"] = provider.summarize()
        report["provider_ok"] = all(c.get("code") == 200 and c.get("finish") != "length" for c in provider.calls)
    report["elapsed"] = round(time.monotonic() - start, 1)
    report["unchanged"] = library.state(root) == base
    report["complete"] = (all(i["passed"] for i in report["questions"].values())
                          and report["provider_ok"] and report["unchanged"])
    rt.write(out, report)
    print(tag, "complete", report["complete"], "seconds", report["elapsed"], flush=True)
    owner.close()
    if not report["complete"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
