"""Synthetic knowledge-base sources and editions; never user files."""
from hashlib import sha256

import pytest
from original_fixtures import overwrite

from app.services.knowledge import engine, evidence, materials

FIRST = ("退款办理指引.md", """# 青禾退款办理指引

文件编号 QH-GD-11，适用范围为青禾试点的商品退款。

## 退款申请登记

申请人提交原订单号、申请金额和收款人信息。登记员完成退款申请登记后发放登记编号。登记只证明收到了申请，不能证明退款已到账。

## 银行入账回单

实际到账金额和时间以收款方银行入账回单为准。核对人员须把回单上的退款流水号与退款申请登记逐项核对。如果缺少银行入账回单，结论应为“无法确认到账”。
""".encode())

SECOND = ("青禾补充登记.txt", """青禾试点退款补充登记

登记编号 QH-RX-739，原订单为 QH-0071。
本次退款申请登记的金额为人民币 8600.00 元。登记日期为 2026 年 11 月 8 日。
审核人员尚未收到收款方银行入账回单，不能确认是否实际到账。
未提交的材料应送到青禾资料室，补件代码为 YS-4826。
""".encode())

DRAFT = "补充登记显示退款已到账，金额为人民币 8600.00 元。"


def document(folder, number, name, data):
    """Store an original and describe it the way library.add records an engine document."""
    parts, blocks = materials.carriers(name, data)
    digest = sha256(data).hexdigest()
    materials.save_original(folder, digest, data)
    pieces, chunks = [], []
    for index, (engine_name, payload, positions) in enumerate(parts, 1):
        did = f"doc-{number}-{index}"
        pieces.append({"id": did, "engine_name": engine_name, "positions": positions,
                       "engine_sha256": sha256(payload).hexdigest()})
        chunks.append({"id": f"chunk-{number}-{index}", "knowledge_id": did, "chunk_index": 0,
                       "content": payload.decode()})
    return {"id": pieces[0]["id"], "name": name, "sha256": digest, "bytes": len(data),
            "engine_name": pieces[0]["engine_name"], "engine_sha256": pieces[0]["engine_sha256"],
            "locations": blocks, "parts": pieces, "chunks": chunks, "scans": {}, "index_only": False,
            "reader": materials.READER}


def page(key, slug, title, page_type, content, refs=(), chunks=()):
    return {"id": key, "slug": slug, "title": title, "page_type": page_type, "version": 1,
            "status": "published", "content": content, "summary": "", "aliases": [],
            "source_refs": list(refs), "chunk_refs": list(chunks), "in_links": [], "out_links": []}


def edition(root, head):
    """One edition with a grounded page, an ungrounded draft and the engine index."""
    folder = root / head
    folder.mkdir(parents=True)
    first = document(folder, 1, *FIRST)
    second = document(folder, 2, *SECOND)
    pages = [
        page("p-guide", "guide", "退款办理指引摘要", "summary", "文件编号 QH-GD-11，适用于商品退款。",
             ["doc-1-1|x"], ["chunk-1-1"]),
        page("p-claim", "claim", "补充登记结论", "summary", DRAFT, ["doc-2-1|x"], ["chunk-2-1"]),
        page("p-index", "index", "Index", "index", "- [[guide]]\n- [[claim]]"),
    ]
    view = {"pages": pages, "documents": [first, second],
            "graph": {"nodes": [{"slug": p["slug"]} for p in pages], "edges": []}}
    engine.write(folder / "view.json", view)
    return view


def damage_original(original, mode):
    if mode.endswith("_changed"):
        overwrite(original, b"changed")
    else:
        original.unlink()


def question_worker(mode, data_dir):
    """Child process with synthetic engine and Harness boundaries, real worker protocol and readback."""
    from contextlib import nullcontext
    import json
    from pathlib import Path
    from types import SimpleNamespace

    from app import paths
    from app.services.knowledge import agent, library, worker

    paths.DATA_DIR = Path(data_dir)
    agent.check_runtime = lambda harness: "synthetic-cli"
    library.serve = lambda root, head, **kw: nullcontext(SimpleNamespace(root=root / head, p=9, kb="syn"))
    relay = worker._relay

    def synthetic(payload):
        provider = relay(payload)

        def respond(*args, **kwargs):
            folder = Path(payload["root"]) / payload["base"]["head"]
            doc = engine.read(folder / "view.json")["documents"][0]
            chunk = doc["chunks"][0]
            if mode.startswith("during"):
                damage_original(folder / "originals" / doc["sha256"], mode)
            provider.calls.append({"role": "dsh", "tools": ["read_wiki"], "tool_replies": int(mode != "no_tool")})
            if mode not in ("no_hit", "no_tool"):
                provider.tool_evidence = [json.dumps(
                    f'<chunk chunk_id="{chunk["id"]}" chunk_index="0"><content>{chunk["content"]}</content></chunk>')]
            if mode == "worksheet":
                return SimpleNamespace(returncode=0, stdout="AA-100 金额100元。".encode())
            if mode.startswith(("answer:", "record:")):
                return SimpleNamespace(returncode=0, stdout=mode.split(":", 1)[1].encode())
            return SimpleNamespace(returncode=0, stdout=b"" if mode == "empty" else b"SYN answer")

        agent.subprocess = SimpleNamespace(run=respond)
        return provider

    if mode.startswith("record:"):  # as record_only does, in the worker's own process
        evidence._statement_risk = lambda answer, pairs, question: None
    worker._relay = synthetic
    worker.main()


@pytest.fixture
def record_only(monkeypatch):
    """Which record a claim belongs to, apart from whether an answer may use the model's own words for it.

    That second check only holds more answers and has its own cases in test_knowledge_statements.
    "Allowed" under this fixture says that the record is right, not that a user sees the answer.
    """
    monkeypatch.setattr(evidence, "_statement_risk", lambda answer, pairs, question: None)
